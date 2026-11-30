from pathlib import Path
import joblib
from common import load_data, select_period, get_client, TEST_START, TEST_END, FEATURES, TARGET_LABEL
import clickhouse_connect
import os
from sklearn.metrics import average_precision_score
import pandas as pd
from datetime import datetime

ARTIFACTS_DIR = Path(__file__).parent / "artifacts"
MODEL_NAMES = ["rf_delay_final", "gb_delay_final"]


def load_test_data():
    client = get_client()
    
    columns = ["Flight_Id", "Flight_Number", "Flight_Date", TARGET_LABEL] + FEATURES
    column_list = ", ".join(columns)
    
    query = f"""
        SELECT {column_list}
        FROM features_delay
        WHERE Flight_Date >= '{TEST_START}' AND Flight_Date <= '{TEST_END}'
    """
    return client.query_df(query)

def build_results (test, probability_predict, model_name):

    results = test[["Flight_Id", "Flight_Number", "Flight_Date", "Reporting_Airline", "Origin_Airport", "Destination_Airport"]].copy()
    results["Delay_Probability"] = probability_predict
    results["Is_Dep_Delay_Greater_Than_15"] = test[TARGET_LABEL]
    results["Model_Name"] = model_name
    results["Scored_At"] = datetime.now()

    return results


def write_predictions_into_table(model_name, results): 

    client = get_client()

    client.command("""
    CREATE TABLE IF NOT EXISTS predictions_delay (
        Flight_Id                    String,
        Flight_Number                String,
        Flight_Date                  Date,
        Reporting_Airline            String,
        Origin_Airport               String,
        Destination_Airport          String,
        Delay_Probability            Float64,
        Is_Dep_Delay_Greater_Than_15 UInt8,
        Model_Name                   String,
        Scored_At                    DateTime
    )
    ENGINE = MergeTree
    ORDER BY (Flight_Date, Reporting_Airline, Flight_Number)
""")

    client.command(
    "ALTER TABLE predictions_delay DELETE WHERE Model_Name = {model:String} SETTINGS mutations_sync = 1",
    parameters={"model": model_name},
)
    client.insert_df("predictions_delay", results)

def write_metrics_into_table(model_name, baseline_probability, pr_auc):
    client = get_client()

    client.command("""
        CREATE TABLE IF NOT EXISTS model_metrics (
            Model_Name                   String,
            Metric                       String,
            Value                        Float64,
            Evaluated_At                 DateTime,
        )
        ENGINE = MergeTree
        ORDER BY (Model_Name, Metric)
    """)
    client.command(
    "ALTER TABLE model_metrics DELETE WHERE Model_Name = {model:String} SETTINGS mutations_sync = 1",
    parameters={"model": model_name},
)

    metrics = pd.DataFrame({
        "Model_Name":   model_name,                          
        "Metric":       ["pr_auc", "baseline_pr_auc", "lift"],
         "Value":       [pr_auc, baseline_probability, pr_auc / baseline_probability],
        "Evaluated_At": datetime.now()
    })

    client.insert_df("model_metrics", metrics)

def main():
    
    test = load_test_data()
    y_test = test[TARGET_LABEL]
    baseline = y_test.mean()
    
    for model_name in MODEL_NAMES:
        pipeline = joblib.load(ARTIFACTS_DIR / f"{model_name}.joblib")

        probability_predict = pipeline.predict_proba(test[FEATURES])[:, 1]

        results = build_results(test, probability_predict, model_name)
        write_predictions_into_table(model_name, results)

        pr_auc = average_precision_score(y_test, probability_predict)
        write_metrics_into_table(model_name, baseline, pr_auc)

        print(f"{model_name}: {len(results)} row, PR-AUC {pr_auc:.4f}, lift {pr_auc / baseline:.3f}")


if __name__ == "__main__":
    main()