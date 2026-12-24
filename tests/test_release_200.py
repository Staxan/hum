"""Проверки hum 2.0.0: единый каталог цен и адаптеры провайдеров."""

from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
catalog = importlib.import_module("hum.catalog")
server = importlib.import_module("hum.server")

A6_ID = "custom-7bfb042954e468c5c8bcef6c"


class SourcesTest(unittest.TestCase):
    def test_registry_matches_provider_by_id_and_host(self):
        self.assertEqual(catalog.source_for({"id": "unorouter"}), catalog.SOURCES[0])
        self.assertEqual(catalog.source_for(
            {"id": "x", "base_url": "https://api-a6api.asia/v1"}).id, "a6api")
        self.assertEqual(catalog.source_for(
            {"id": "x", "base_url": "https://a6api666.top/v1"}).id, "a6api")
        self.assertIsNone(catalog.source_for(
            {"id": "other", "base_url": "https://api.example.org/v1"}))

    def test_catalog_for_returns_none_without_adapter(self):
        self.assertIsNone(catalog.catalog_for(
            {"id": "other", "base_url": "https://api.example.org/v1", "models": ["m"]}))


class UnorouterTest(unittest.TestCase):
    def test_public_catalog_prices_and_metadata(self):
        public = {"models": [{
            "model_name": "glm-5.3", "vendor": "Zhipu", "type": "text",
            "is_free": False, "online": True, "chat": True,
            "input_price": 0.05103, "output_price": 0.16038,
            "original_input_price": 1.26, "original_output_price": 3.96,
            "tags": ["Text", "Reasoning"], "supported_endpoint_types": ["openai"],
            "release_ts": 1787086655000, "uptime_24h": 99.9,
            "success_rate": 95, "avg_latency_ms": 11062}]}
        api = {"data": [{"id": "glm-5.3", "owned_by": "Zhipu"}]}
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"HERMES_HOME": home}):
            with patch.object(catalog, "_get_json", side_effect=[
                    (True, public), (True, api)]), patch.object(
                    catalog.UnorouterSource, "_meta",
                    return_value={"context_window": 1000000, "supports_tools": True}):
                data = catalog.catalog_for({"id": "unorouter", "models": []})
        row = data["models"][0]
        self.assertEqual(row["id"], "glm-5.3")
        self.assertEqual(row["input_price"], 0.05103)
        self.assertEqual(row["original_input_price"], 1.26)
        self.assertEqual(row["context_window"], 1000000)
        self.assertTrue(row["supports_tools"])
        self.assertEqual(data["sources"]["price_source"], "UnoRouter")
        self.assertFalse(data["stale"])

    def test_metadata_payload_maps_fields(self):
        raw = {"metadata": {
            "contextWindow": 1000000, "maxInputTokens": 1000000, "maxOutputTokens": 943718,
            "inputModalities": ["text", "image"], "outputModalities": ["text"],
            "series": "Other", "categories": ["programming"],
            "supportsTools": True, "supportsCache": True, "isReasoning": True,
            "supportedParametersAll": ["temperature"]}}
        with patch.object(catalog, "_get_json", return_value=(True, raw)):
            meta = catalog.UnorouterSource()._meta("glm-5.3")
        self.assertEqual(meta["context_window"], 1000000)
        self.assertTrue(meta["supports_vision"])  # картинка есть в inputModalities
        self.assertTrue(meta["is_reasoning"])
        self.assertEqual(meta["max_output_tokens"], 943718)


class A6ApiTest(unittest.TestCase):
    def _pricing(self, *names):
        return {"vendors": [{"id": 17, "name": "OpenAI"}],
                "data": [{"model_name": n, "vendor_id": 17, "quota_type": 0,
                          "supported_endpoint_types": ["openai"]} for n in names]}

    def _hot(self, *items):
        return {"data": {"items": list(items)}}

    def test_catalog_uses_minimum_across_channels(self):
        pricing = self._pricing("gpt-5.6", "gpt-image-2")
        hot = self._hot(
            {"model_name": "gpt-5.6", "brand": "OpenAI", "charge_type": "per_token",
             "min_input_price_micros": 60000, "min_per_request_price_micros": 0,
             "listing_count": 9, "category": "text"},
            {"model_name": "gpt-image-2", "brand": "OpenAI", "charge_type": "per_request",
             "min_input_price_micros": 0, "min_per_request_price_micros": 99,
             "listing_count": 106, "category": "image"})
        provider = {"id": A6_ID, "name": "a6api$", "base_url": "https://api-a6api.asia/v1",
                    "models": ["gpt-5.6", "gpt-image-2"]}
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"HERMES_HOME": home}):
            with patch.object(catalog, "_get_json", side_effect=[
                    (True, pricing), (True, hot)]), patch.object(
                    catalog.A6ApiSource, "_detail", return_value=None):
                data = catalog.catalog_for(provider)
        by_id = {m["id"]: m for m in data["models"]}
        text = by_id["gpt-5.6"]
        self.assertEqual(text["vendor"], "OpenAI")
        self.assertAlmostEqual(text["input_price"], 0.06)
        self.assertEqual(text["channels"], 9)
        self.assertTrue(text["price_from"])
        self.assertEqual(text["type"], "text")
        image = by_id["gpt-image-2"]
        self.assertEqual(image["type"], "image")
        self.assertIsNone(image["input_price"])
        self.assertAlmostEqual(image["per_request_price"], 0.000099)
        self.assertEqual(image["channels"], 106)
        self.assertEqual(data["sources"]["price_source"], "a6api.cc")

    def test_catalog_only_contains_provider_models(self):
        pricing = self._pricing("gpt-5.6", "other-model")
        hot = self._hot(
            {"model_name": "gpt-5.6", "charge_type": "per_token",
             "min_input_price_micros": 60000, "listing_count": 9},
            {"model_name": "other-model", "charge_type": "per_token",
             "min_input_price_micros": 1, "listing_count": 1})
        provider = {"id": A6_ID, "name": "a6api$", "base_url": "https://api-a6api.asia/v1",
                    "models": ["gpt-5.6"]}
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"HERMES_HOME": home}):
            with patch.object(catalog, "_get_json", side_effect=[
                    (True, pricing), (True, hot)]), patch.object(
                    catalog.A6ApiSource, "_detail", return_value=None):
                data = catalog.catalog_for(provider)
        self.assertEqual([m["id"] for m in data["models"]], ["gpt-5.6"])

    def test_detail_reads_output_and_quality(self):
        payload = {"data": {"total": 204, "items": [{
            "model_name": "deepseek-v4.1-flash-1214", "charge_type": "per_token",
            "input_price_micros": 1500, "output_price_micros": 6000,
            "cache_read_price_micros": 30, "cache_write_price_micros": 1500,
            "per_request_price_micros": 0, "listing_availability": 1,
            "recent_success_rate": 9600, "recent_p50_ms": 30057}]}}
        with patch.object(catalog, "_get_json", return_value=(True, payload)):
            fields = catalog.A6ApiSource()._detail("deepseek-v4.1-flash-1214")
        self.assertAlmostEqual(fields["input_price"], 0.0015)
        self.assertAlmostEqual(fields["output_price"], 0.006)
        self.assertAlmostEqual(fields["cache_read_price"], 0.00003)
        self.assertEqual(fields["channels"], 204)
        self.assertEqual(fields["success_rate"], 96.0)
        self.assertEqual(fields["avg_latency_ms"], 30057)
        self.assertTrue(fields["online"])

    def test_detail_per_request_has_no_token_price(self):
        payload = {"data": {"total": 106, "items": [{
            "charge_type": "per_request", "input_price_micros": 0,
            "output_price_micros": 360000, "per_request_price_micros": 360000,
            "listing_availability": 1}]}}
        with patch.object(catalog, "_get_json", return_value=(True, payload)):
            fields = catalog.A6ApiSource()._detail("gpt-image-2")
        self.assertIsNone(fields["input_price"])
        self.assertIsNone(fields["output_price"])
        self.assertAlmostEqual(fields["per_request_price"], 0.36)
        self.assertTrue(fields["is_fixed_price"])

    def test_provider_catalog_uses_registry(self):
        provider = {"id": A6_ID, "name": "a6api$",
                    "base_url": "https://api-a6api.asia/v1", "models": ["gpt-5.6"]}
        expected = {"models": [{"id": "gpt-5.6"}],
                    "sources": {"price_source": "a6api.cc"}, "stale": False}
        with patch.object(server, "public_provider", return_value=provider), patch.object(
                catalog, "catalog_for", return_value=expected) as call:
            data = server.provider_catalog(A6_ID)
        self.assertIs(data, expected)
        call.assert_called_once()


class InterfaceTest(unittest.TestCase):
    def test_price_label_and_style(self):
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        style = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
        self.assertIn("fromLabel", app)
        self.assertIn("от ${fmtPrice", app)
        self.assertIn(".from {", style)

    def test_source_label_uses_adapter_name(self):
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("src.price_source", app)
        self.assertNotIn("page_metadata", app)


if __name__ == "__main__":
    unittest.main()
