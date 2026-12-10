"""The 30-minute Forsta check (scripts/weekly_forsta.py) republishes the Fieldwork files of only the surveys it just
kept (etl/fieldwork.py publish(only=…)), not all of them (~146 s a run while a survey was in field, ~100 runs a week):
the other surveys' files are left untouched, and every file still equals a full rebuild's. Each survey.xml's
conditions are parsed once per publish, not twice."""
import gzip
import json
import os

from etl import fieldwork, publish
from tests.test_fieldwork import FIXTURE, XML

NEW, OLD = "selfserve/58f/261003", "selfserve/58f/250600"


def keep_two_surveys() -> None:
    """Two surveys' records and the company's, as collect() keeps them."""
    fieldwork.store(NEW, {**{k: FIXTURE[k] for k in ("survey", "completions", "dropouts", "warnings")}, "survey_xml": XML.encode()})
    fieldwork.store(OLD, {"survey": {**FIXTURE["survey"], "title": "Old", "dateLaunched": "2025-06-02T13:00:00Z"},
                          "completions": FIXTURE["completions"], "survey_xml": XML.encode()})
    fieldwork.store("", {"historical": [NEW, OLD, "selfserve/58f/unloaded"]})


def published_waves(out) -> None:
    """A published waves list naming the two surveys, as fieldwork.publish reads it."""
    (out / "api/v1").mkdir(parents=True)
    (out / "api/v1/waves.json.gz").write_bytes(gzip.compress(json.dumps([
        {"survey_id": 532, "source_ref": NEW, "wave_date": "2026-11-02", "title": "Weekly"},
        {"survey_id": 90, "source_ref": OLD, "wave_date": "2025-06-02", "title": "Old"}]).encode()))


def contents(out) -> dict:
    """Every published file under out, unzipped, by its path: to compare two builds byte for byte."""
    return {str(f.relative_to(out)): gzip.decompress(f.read_bytes()) for f in out.rglob("*.json.gz")}


def test_only_the_surveys_kept_this_run_are_rebuilt_and_the_files_equal_a_full_rebuild(csi_db, tmp_path, monkeypatch):
    keep_two_surveys()
    part, full = tmp_path / "part", tmp_path / "full"
    published_waves(part)
    published_waves(full)
    fieldwork.publish(part, publish.write)
    for f in part.rglob("*.json.gz"):
        os.utime(f, (0, 0))
    fieldwork.store(NEW, {"completions": {"rows": [{"formula": "qualified", "cells": [{"raw": 410}]}]}})   # the survey in field moved
    asked = []
    reasons = fieldwork.reasons
    monkeypatch.setattr(fieldwork, "reasons", lambda ids: asked.append(ids) or reasons(ids))
    fieldwork.publish(part, publish.write, only=[NEW])
    assert asked == [[532]]                                            # the respondents of the rebuilt survey only
    untouched = {"api/v1/admin/forsta/selfserve.58f.250600.json.gz", "api/v1/waves/90/logic.json.gz", "api/v1/waves.json.gz"}
    assert {str(f.relative_to(part)) for f in part.rglob("*.json.gz") if f.stat().st_mtime == 0} == untouched
    fieldwork.publish(full, publish.write)
    assert contents(part) == contents(full)
    line = json.loads(contents(part)["api/v1/admin/fieldwork.json.gz"])["surveys"]
    assert [(s["path"], s["qualified"]) for s in line] == [(NEW, 410), (OLD, 403)]


def test_each_survey_xml_is_parsed_once(csi_db, tmp_path, monkeypatch):
    keep_two_surveys()
    published_waves(tmp_path)
    parsed = []
    logic = fieldwork.logic
    monkeypatch.setattr(fieldwork, "logic", lambda xml: parsed.append(xml) or logic(xml))
    fieldwork.publish(tmp_path, publish.write)
    assert len(parsed) == 2
    assert json.loads(contents(tmp_path)["api/v1/admin/fieldwork.json.gz"])["surveys"][0]["conditions"] == 2
