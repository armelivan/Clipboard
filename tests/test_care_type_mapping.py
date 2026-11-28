"""Website care labels must map to valid CRM care_type values."""

from __future__ import annotations

import unittest

from reconciliation import _create_payload_from_facility, map_care_type_to_crm


class CareTypeMappingTests(unittest.TestCase):
    def test_maps_website_short_term_to_skilled_nursing(self) -> None:
        self.assertEqual(
            map_care_type_to_crm(
                care_offerings=["Short-Term Rehabilitation & Nursing"],
            ),
            "Skilled Nursing",
        )

    def test_maps_memory_support_to_memory_care(self) -> None:
        self.assertEqual(
            map_care_type_to_crm(care_offerings=["Memory Support"]),
            "Memory Care",
        )

    def test_keeps_valid_crm_care_type(self) -> None:
        self.assertEqual(
            map_care_type_to_crm(care_type="Skilled Nursing"),
            "Skilled Nursing",
        )

    def test_unknown_label_stays_blank(self) -> None:
        self.assertEqual(
            map_care_type_to_crm(care_offerings=["Day Program"]),
            "",
        )

    def test_create_payload_uses_mapped_care_type(self) -> None:
        payload = _create_payload_from_facility(
            {
                "name": "Bellhaven of Batavia",
                "street": "2000 Hospital Dr",
                "city": "Batavia",
                "state": "OH",
                "zip": "45103",
                "phone": "(231) 698-3092",
                "care_offerings": ["Short-Term Rehabilitation & Nursing"],
            },
            parent_id="PARENT",
        )
        self.assertEqual(payload["care_type"], "Skilled Nursing")


if __name__ == "__main__":
    unittest.main()
