"""HTTP smoke test covering ASGI lifespan, scoring, MCP and policy."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pandas as pd
from fastapi.testclient import TestClient
from app.main import ROOT, app


def main():
    txn = pd.read_csv(ROOT / "data/demo_transactions.csv").iloc[0].to_dict()
    txn.pop("is_fraud")
    with TestClient(app) as client:
        response = client.post("/api/analyze", json=txn)
        response.raise_for_status()
        data = response.json()
        if (data["evidence"]["tool_status"]["customer_history"] != "success"
                or data["decision"]["transaction_id"] != txn["transaction_id"]):
            raise RuntimeError("Incomplete evidence or mismatched decision")
        print("ASGI / model / MCP / policy OK",
              "detector=" + data["detector"]["execution"]["mode"],
              "critic=" + data["critic"]["execution"]["mode"])


if __name__ == "__main__":
    main()
