"""Stable processed-source bytes across Windows/Linux; no frozen file migration."""
import hashlib
import os
from unittest.mock import patch

import pandas as pd

from app.storage import get_dataset, save_dataset


def test_same_frame_has_identical_processed_hash_across_host_line_endings(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    frame = pd.DataFrame([{
        "invoice_no": "1", "stock_code": "A", "description": "Alpha\nBeta", "quantity": 2,
        "invoice_date": pd.Timestamp("2011-03-01"), "unit_price": 2.5, "customer_id": pd.NA, "country": "UK",
    }])
    paths = []
    for i, host_newline in enumerate(("\n", "\r\n"), start=1):
        ident = "dataset_" + f"{i:016x}"
        with patch.object(os, "linesep", host_newline):
            save_dataset(ident, frame)
        paths.append(tmp_path / "datasets" / f"{ident}.csv")
    expected = ("invoice_no,stock_code,description,quantity,invoice_date,unit_price,customer_id,country\r\n"
                '1,A,"Alpha\nBeta",2,2011-03-01 00:00:00,2.5,,UK\r\n').encode()
    assert paths[0].read_bytes() == paths[1].read_bytes() == expected
    assert hashlib.sha256(paths[0].read_bytes()).digest() == hashlib.sha256(expected).digest()
    restored = get_dataset("dataset_0000000000000001")
    assert restored.loc[0, "description"] == "Alpha\nBeta"
    assert pd.isna(restored.loc[0, "customer_id"])
    assert restored.loc[0, "quantity"] * restored.loc[0, "unit_price"] == 5.0
