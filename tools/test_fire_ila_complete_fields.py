"""Fire ILA field-contract regressions. Real composition, offline evidence only."""
if __name__ == "__main__":
    from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "frontend")]
from tools import _report_quality_fixture as FX
TMP = tempfile.TemporaryDirectory(prefix="fire_ila_fields_")
FX.offline(TMP.name)
from backend.api import report as R
from backend.rag import fire_ila_fields as F


def fixture():
    return dict(department="Fire", report_type="ILA", sub_type="Fire",
        raw_fields=dict(insured="Synthetic Components Ltd.", policy_no="SYN/1",
            date_of_loss="01-11-2026", date_of_survey="03-11-2026",
            _fire_evidence_package=json.dumps({"survey": {"our_observation_allowed": True}})),
        field_provenance={})


def event(value="02/11/2026", field="date_of_loss", event_type="INCIDENT"):
    return dict(value=value, field=field, event_type=event_type, status="RECORDED_IN_DOCUMENT",
                source="Incident.pdf", pages="2")


class CompleteFields(unittest.TestCase):
    def test_registry_covers_every_schema_field(self):
        from backend.rag.report_schema import get_schema
        rows = F.registry()
        self.assertFalse(set(f.key for f in get_schema("Fire", "ILA", "Fire")) - {r["key"] for r in rows})
        self.assertEqual(len(rows), len({r["key"] for r in rows}))
        self.assertTrue(all(r["supporting_evidence"] and r["precedence"] for r in rows))

    def test_printed_inventory_includes_custom_rows_nested_cells_and_all_makers(self):
        model = {"page1": {"box": [["Insured", "Example"]]}, "sections": [
            {"key": "custom", "rows": [{"label": "Custom", "value": "Custom value", "items_table":
                {"headers": ["Item"], "body": [{"group": "Reported damage"}, {"cells": ["Motor"]}]}}]},
            {"key": "eyewitness", "blocks": [{"intro": ["First maker"], "quote": ["Full account one"]},
                                              {"intro": ["Second maker"], "quote": ["Full account two"]}]}]}
        values = [r["actual"] for r in F.printed_fields(model)]
        for expected in ("Example", "Custom value", "Motor", "Reported damage", "Full account one", "Full account two"):
            self.assertIn(expected, values)

    def test_recover_blank_date_in_actual_composer_without_mutating_input(self):
        r = fixture(); r["raw_fields"].update(date_of_loss="To Be Filled By User", _event_facts=json.dumps([event()]))
        before = copy.deepcopy(r); model = R.compose_fire_ila(r)
        self.assertEqual(model["values"].get("date_of_loss"), "02-11-2026")
        self.assertEqual(r, before)
        self.assertIn("Incident.pdf", model["values"]["_fire_ila_field_recovery"])
        detail = next(s for s in model["sections"] if s["key"] == "claim_details")
        self.assertIn("02-11-2026", str(detail))

    def test_preserve_api_manual_valid_values_and_deliberate_blank(self):
        for source, value in (("api", "01-11-2026"), ("website_api", "01-11-2026"),
                              ("manual", ""), ("user", ""), ("user_saved", "01-11-2026"),
                              ("authorized_override", "01-11-2026"), ("repo:Verified.pdf", "01-11-2026")):
            with self.subTest(source=source):
                raw, prov, audit = F.recover({"date_of_loss": value, "_event_facts": [event()]}, {"date_of_loss": {"source": source}})
                self.assertEqual(raw["date_of_loss"], value); self.assertEqual(audit, [])

    def test_nulls_and_meaningful_states_are_distinct(self):
        for value in (None, "", "null", "To Be Filled By User"):
            self.assertTrue(F.missing(value))
        self.assertFalse(F.missing("Awaited"))
        for value in ("Not applicable", "N/A", "Not provided", "Not verified", "Disputed", "Surveyor to confirm", 0, "0"):
            self.assertFalse(F.missing(value))
            raw, _, _ = F.recover({"date_of_loss": value, "_event_facts": [event()]}, {})
            self.assertEqual(raw["date_of_loss"], value)

    def test_awaited_can_advance_on_evidence_with_previous_state_retained(self):
        raw, _, audit = F.recover({"date_of_loss": "Awaited", "_event_facts": [event()]}, {})
        self.assertEqual(raw["date_of_loss"], "02-11-2026")
        self.assertEqual(audit[0]["previous_value"], "Awaited")
        raw, _, audit = F.recover({"date_of_loss": "Awaited"}, {})
        self.assertEqual(raw["date_of_loss"], "Awaited")

    def test_conflicting_or_malformed_documentary_dates_are_not_guessed(self):
        for facts in ([event(), event("04/11/2026")], [event("32/11/2026")],
                      [event(), event("unclear")], [dict(event(), pages="")],
                      [dict(event(), status="generation_failed")]):
            raw, _, audit = F.recover({"date_of_loss": None, "_event_facts": facts}, {})
            self.assertIsNone(raw["date_of_loss"])
            self.assertTrue(audit)

    def test_appointment_and_statement_do_not_become_survey_attendance(self):
        raw, _, _ = F.recover({"date_of_survey": None, "_event_facts": [event(field="statement_date", event_type="STATEMENT"),
            event(field="date_of_appointment", event_type="APPOINTMENT")]}, {})
        self.assertIsNone(raw["date_of_survey"])

    def test_intimation_aliases_and_dates_match_the_same_event(self):
        for key in ("date_of_intimation", "intimation_date"):
            raw, _, _ = F.recover({"_event_facts": [event(field=key, event_type="INTIMATION")]}, {})
            self.assertEqual(raw["date_of_intimation"], "02-11-2026")

    def test_safe_and_replacement_source_rows_do_not_print_as_damage(self):
        r = fixture()
        rows = [dict(item="Lathe", quantity="1", condition="Burnt", row_id="A#1"),
                dict(item="Press", quantity="1", condition="Sound / unaffected", row_id="A#2"),
                dict(item="Replacement controller", quantity="1", condition="New", equipment_role="REPLACEMENT", row_id="A#3"),
                dict(item="FAR-only generator", quantity="1", property_relationship="INVENTORY", row_id="A#4")]
        r["raw_fields"]["fire_item_rows_source"] = json.dumps(rows)
        before = copy.deepcopy(r)
        model = R.compose_fire_ila(r)
        table = json.loads(model["values"]["affected_items_rows"])
        self.assertEqual([x["item"] for x in table], ["Lathe"])
        self.assertEqual(len(json.loads(model["values"]["_fire_ila_excluded_inventory"])), 3)
        self.assertEqual(r, before)

    def test_all_sound_source_rows_do_not_reappear_via_text_fallback(self):
        r = fixture(); r["raw_fields"].update(fire_item_rows_source=json.dumps([dict(item="Safe press", condition="Unaffected")]),
            affected_item_name="Safe press", affected_items_specification="Safe press")
        self.assertEqual(json.loads(R.compose_fire_ila(r)["values"]["affected_items_rows"]), [])

    def test_manual_affected_rows_survive_and_sound_row_requires_review(self):
        r = fixture(); rows = [dict(item="Press", condition="Sound / unaffected", quantity="1")]
        r["raw_fields"]["affected_items_rows"] = json.dumps(rows)
        r["field_provenance"]["affected_items_rows"] = {"source": "manual"}
        m = R.compose_fire_ila(r)
        self.assertEqual(len(json.loads(m["values"]["affected_items_rows"])), 1)
        self.assertIn("UNAFFECTED_ITEM_IN_MANUAL_TABLE", m["values"]["_narrative_consistency"])

    def test_manual_empty_table_is_not_refilled_from_source_inventory(self):
        r = fixture()
        r["raw_fields"].update(affected_items_rows="[]", fire_item_rows_source=json.dumps([
            dict(item="Motor", quantity="1", condition="Burnt")]), affected_item_name="Motor")
        r["field_provenance"]["affected_items_rows"] = {"source": "manual"}
        self.assertEqual(json.loads(R.compose_fire_ila(r)["values"]["affected_items_rows"]), [])

    def test_lor_date_does_not_assert_all_documents_remain_outstanding(self):
        r = fixture(); r["raw_fields"].update(lor_date="04-11-2026", documents_collected="Policy copy")
        # 2026-11-21 (CLAUDE.md §6.7 STATUS): the standard sentence with the LOR date; a record of
        # documents collected that contradicts its wording is STATUS_TEMPLATE_REVIEW (FINAL waits)
        v = R.compose_fire_ila(r)["values"]
        status = v["fire_status"]
        self.assertEqual(status, R.FIRE_LOR_STATUS.format(date="04-11-2026"))
        self.assertIn("STATUS_TEMPLATE_REVIEW", v["_narrative_consistency"])

    def test_missing_survey_package_does_not_establish_physical_inspection(self):
        r = fixture(); r["raw_fields"].pop("_fire_evidence_package")
        # 2026-11-21: the approved Provision wording stands; no survey evidence -> the survey
        # evidence item AND a CRITICAL inspection item, both release items for FINAL
        m = R.compose_fire_ila(r)
        self.assertIn("physical inspection", m["values"]["fire_provision_text"])
        f = json.loads(m["values"]["_narrative_consistency"])
        self.assertIn("SURVEY_EVIDENCE_NOT_ESTABLISHED", [x["code"] for x in f])
        self.assertIn(("PHYSICAL_INSPECTION_NOT_ESTABLISHED", "provision", "critical"),
                      [(x["code"], x["section"], x["severity"]) for x in f])

    def test_limited_preamble_retains_recorded_site_and_formats_lor_date(self):
        r=fixture();r['raw_fields'].pop('_fire_evidence_package')
        r['raw_fields'].update(fire_survey_location='Repair workshop',lor_date='04 Nov 2026')
        # 2026-11-21: the recorded survey site is named in the approved preamble wording; the
        # unverified attendance is a release item; STATUS the standard sentence, date formatted
        m=R.compose_fire_ila(r)
        self.assertIn('Repair workshop',m['values']['fire_preamble'])
        self.assertIn('SURVEY_EVIDENCE_NOT_ESTABLISHED',m['values']['_narrative_consistency'])
        self.assertEqual(m['values']['fire_status'],R.FIRE_LOR_STATUS.format(date='04-11-2026'))

    def test_invalid_lor_date_remains_an_explicit_review_requirement(self):
        r=fixture();r['raw_fields']['lor_date']='not verified'
        # 2026-11-21: an invalid LOR date is never printed -- the standard sentence keeps the red
        # slot -- and stays an explicit release item
        m=R.compose_fire_ila(r)
        self.assertNotIn('not verified',m['values']['fire_status'])
        self.assertEqual(m['values']['fire_status'],R.FIRE_LOR_STATUS.format(date='['+R.FIRE_USER_FILL+']'))
        self.assertIn('LOR_STATUS_UNVERIFIED',m['values']['_narrative_consistency'])

    def test_unreliable_attendance_is_qualified_without_clearing_source_review(self):
        r=fixture();r['raw_fields'].update(fire_observations=(
            'We surveyed the loss location at Synthetic works on 03-11-2026. '
            'The original equipment was unavailable.'),
            _fire_evidence_package=json.dumps({'survey':{'our_observation_allowed':False,
                'records':[{'document':'JIR.pdf','page':1,'reliable':False}]}}))
        m=R.compose_fire_ila(r)
        self.assertNotIn('We surveyed',m['values']['fire_observations_final'])
        self.assertIn('Synthetic works',m['values']['fire_observations_final'])
        self.assertIn('original equipment was unavailable',m['values']['fire_observations_final'])
        self.assertIn('SURVEY_ATTENDANCE_SOURCE_REVIEW',m['values']['_narrative_consistency'])

    def test_conflicted_circumstances_include_api_anchor_and_keep_document_account(self):
        r=fixture();r['field_provenance']['date_of_loss']={'source':'website_api'}
        r['raw_fields'].update(fire_circumstances='The witness reported storm winds on 02-11-2026.',
                              _event_facts=json.dumps([event()]))
        m=R.compose_fire_ila(r)
        text=str(next(s for s in m['sections'] if s['key']=='circumstances'))
        self.assertIn('01-11-2026',text);self.assertIn('02-11-2026',text)
        self.assertIn('reconciliation',text)

    def test_annexure_cleanup_does_not_leave_stray_punctuation(self):
        r=fixture();r['raw_fields']['about_the_insured']='The insured supplies panels, attached as (Annexure: JIR).'
        text=str(next(s for s in R.compose_fire_ila(r)['sections'] if s['key']=='about'))
        self.assertNotIn(',.',text);self.assertIn('supplies panels.',text)

    def test_occupancy_judgement_requires_verified_survey_and_preserves_manual(self):
        r=fixture();r['raw_fields'].update(fire_policy_occupancy='Workshop',
            fire_semantic=json.dumps({'actual_premises_use':'a workshop','occupancy_conforms':'yes'}),
            _fire_evidence_package=json.dumps({'survey':{'our_observation_allowed':False}}))
        model=R.compose_fire_ila(r)
        text=str(next(s for s in model['sections'] if s['key']=='purview'))
        self.assertNotIn('On verification during the course of survey',text)
        self.assertIn('subject to verification',text)
        r['raw_fields']['fire_pp_occupancy']='Surveyor-approved occupancy wording.'
        r['field_provenance']['fire_pp_occupancy']={'source':'manual'}
        self.assertIn('Surveyor-approved occupancy wording.',str(R.compose_fire_ila(r)['sections']))

    def test_ten_distinct_circumstances_and_observations_survive(self):
        r = fixture()
        points = ["Finding %s records a separate technical limitation affecting verification of the equipment in this particular inspection." % n for n in range(1, 11)]
        r["raw_fields"].update(fire_circumstances="\n\n".join(points), fire_observations_final="\n".join("- " + p for p in points))
        r["field_provenance"]["fire_observations_final"] = {"source": "manual"}
        m = R.compose_fire_ila(r)
        for section in ("circumstances", "observations"):
            text = str(next(s for s in m["sections"] if s["key"] == section))
            self.assertTrue(all(p in text for p in points))

    def test_fsr_circumstances_prompt_stays_identical(self):
        from backend.rag import repo_narrative as N
        self.assertEqual(N._p_fire_circumstances("Facts", "Fire", N.FIRE_FSR_DEPTH), N._p_fsr_circumstances("Facts"))
        self.assertIn("up to 10", N._p_fire_circumstances("Facts", "Fire"))

    def test_render_does_not_call_providers(self):
        r = fixture()
        with patch("backend.rag.repo_narrative.generate_narrative", side_effect=AssertionError("unexpected paid drafting")):
            before = FX.NET["calls"]
            R.compose_fire_ila(r)
            self.assertEqual(FX.NET["calls"], before)

if __name__ == "__main__":
    try:
        unittest.main()
    finally:
        TMP.cleanup()
