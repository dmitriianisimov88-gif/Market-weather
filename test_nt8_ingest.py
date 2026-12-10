import os
import time
import unittest
from unittest.mock import patch
from flask import Flask
import nt8_ingest as receiver

class ReceiverTests(unittest.TestCase):
    def test_receiver(self):
        app = Flask(__name__)
        app.register_blueprint(receiver.nt8)
        c = app.test_client()
        receiver._latest = None
        with patch.dict(os.environ, {"MW_NT8_KEY": "test-only"}):
            h = {"Authorization": "Bearer test-only"}
            d = dict(synthetic=True, instrument="ES 03-27", timestamp=time.time(), price=7000)
            self.assertEqual(c.post("/api/nt8/ingest", json=d).status_code, 401)
            self.assertEqual(c.post("/api/nt8/ingest", json=dict(d, synthetic=False), headers=h).status_code, 400)
            self.assertEqual(c.post("/api/nt8/ingest", json=dict(d, timestamp=time.time()-60), headers=h).status_code, 400)
            self.assertEqual(c.post("/api/nt8/ingest", json=d, headers=h).status_code, 200)
            self.assertTrue(c.get("/api/nt8/status", headers=h).json["online"])
            self.assertEqual(c.post("/api/nt8/ingest", json=d, headers=h).status_code, 409)

if __name__ == "__main__":
    unittest.main()
