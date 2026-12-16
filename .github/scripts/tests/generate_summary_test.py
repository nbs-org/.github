from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.tests import generate_summary as gs


def test_generate_reports_writes_html_markdown_and_app_json(
    tmp_path, monkeypatch, mk_testcase, write_junit_xml
):
    xml_path = tmp_path / "junit.xml"
    write_junit_xml(xml_path, mk_testcase(failure="Test failed"))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("BUILD_FAILED_COUNT", "0")
    monkeypatch.setenv("GITHUB_JOB_ID", "1001")

    gs.generate_reports(
        [("Tests", "ya-test.html", str(xml_path))],
        summary_out_path=str(tmp_path),
        summary_out_env_path=str(tmp_path / "summary.md"),
        summary_url_prefix="https://reports/",
        test_exit_code=124,
        test_time="45",
    )

    assert (tmp_path / "ya-test.html").is_file()
    assert (tmp_path / "summary.md").is_file()
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["job_id"] == 1001
    assert summary["elapsed_seconds"] == 45
    assert summary["exit_code"] == 124
    assert summary["reports"][0]["counts"]["FAIL"] == 1


def test_local_report_failure_is_not_suppressed(tmp_path, mk_testcase, write_junit_xml):
    xml_path = tmp_path / "junit.xml"
    write_junit_xml(xml_path, mk_testcase())
    with pytest.raises(IsADirectoryError):
        gs.generate_reports(
            [("Tests", "tests.html", str(xml_path))],
            summary_out_path=str(tmp_path),
            summary_out_env_path=str(tmp_path),
            summary_url_prefix="https://reports/",
        )


def test_from_junit_marks_fail_build_timeout_and_logs_directory(mk_testcase) -> None:
    case = mk_testcase(
        failure="Killed by timeout; skipped due to a failed build",
        props={
            "url:logs_directory": "https://logs/path",
            "url:stdout": "https://stdout",
        },
    )

    result = gs.TestResult.from_junit(case)

    assert result.status == gs.TestStatus.FAIL_BUILD
    assert result.is_timed_out is True
    assert result.log_urls["DIR"] == "https://logs/path/index.html"
    assert result.log_urls["stdout"] == "https://stdout"


def test_from_junit_normalizes_non_finite_elapsed(mk_testcase) -> None:
    for value in ("NaN", "Infinity", "-Infinity"):
        result = gs.TestResult.from_junit(mk_testcase(time=value))

        assert result.elapsed == 0.0


def test_gen_summary_creates_html_and_aggregates_counters(
    tmp_path: Path, mk_testcase, write_junit_xml
) -> None:
    xml_path = tmp_path / "junit.xml"
    write_junit_xml(
        xml_path,
        mk_testcase(classname="a", name="pass"),
        mk_testcase(classname="a", name="fail", failure="boom"),
        mk_testcase(classname="a", name="mute", props={"mute": "rule-1"}),
    )

    summary = gs.gen_summary(
        "https://summary/",
        str(tmp_path),
        [("Tests", "ya-test.html", str(xml_path))],
        trace_report_url="https://reports.example/trace.html",
    )

    assert summary.is_empty is False
    assert len(summary.lines) == 1

    line = summary.lines[0]
    assert line.test_count == 3
    assert line.passed == 1
    assert line.failed == 1
    assert line.muted == 1

    html = (tmp_path / "ya-test.html").read_text()
    assert 'id="FAIL"' in html
    assert "a/fail" in html
    assert "Summary dir file listing" in html
    assert 'href="https://reports.example/trace.html"' in html
    assert "best-effort basis and may be missing" in html


def test_gen_summary_links_build_errors_in_fail_build_html(
    tmp_path: Path, mk_testcase, write_junit_xml
) -> None:
    xml_path = tmp_path / "junit.xml"
    write_junit_xml(
        xml_path,
        mk_testcase(
            classname="",
            name="unittest",
            failure=(
                "skipped due to a failed build\n"
                "Depends on broken: cloud/blockstore/libs/common/ut"
            ),
        ),
        suite_name="cloud/blockstore/libs/common/ut",
    )

    gs.gen_summary(
        "",
        str(tmp_path),
        [("Tests", "ya-test.html", str(xml_path))],
        build_error_log_url="build_errors.html",
    )

    html = (tmp_path / "ya-test.html").read_text()
    assert '<h1 id="FAIL_BUILD">FAIL_BUILD (1)</h1>' in html
    assert 'href="build_errors.html">Build errors</a>' in html
    assert (
        'href="build_errors.html#cloud-blockstore-libs-common-ut">BUILD ERRORS</a>'
        in html
    )
    assert "cloud/blockstore/libs/common/ut/unittest" in html
    assert "<td>/unittest</td>" not in html


def test_gen_summary_counts_renders_plain_number_table(
    tmp_path: Path, mk_testcase, write_junit_xml
) -> None:
    xml_path = tmp_path / "junit.xml"
    write_junit_xml(
        xml_path,
        mk_testcase(classname="a", name="pass"),
        mk_testcase(classname="a", name="fail", failure="boom"),
        mk_testcase(classname="a", name="mute", props={"mute": "rule-1"}),
    )

    summary = gs.gen_summary_counts([("GA Scripts pytest", str(xml_path))])
    markdown = gs.render_summary_markdown(summary)

    assert (
        "| TESTS | PASSED | ERRORS | FAILED | FAILED BUILD | SKIPPED | MUTED"
        in markdown
    )
    assert "| 3 | 1 | 0 | 1 | 0 | 0 | 1 |" in markdown
    assert "[3](" not in markdown
    assert "[1](None#PASS)" not in markdown


def test_mute_rules_link_to_the_tested_source_revision(monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", "nbs-org/.github")
    monkeypatch.setenv("NBS_SOURCE_REPOSITORY", "example/nbs")
    monkeypatch.setenv("NBS_SOURCE_SHA", "a" * 40)
    summary = gs.TestSummary()
    rendered = "\n".join(summary.render(add_footnote=True))
    assert f"https://github.com/example/nbs/tree/{'a' * 40}/.github/config" in rendered
    assert "nbs-org/.github/tree" not in rendered


def test_write_summary_writes_markdown_table_and_footnote(tmp_path: Path) -> None:
    line = gs.TestSummaryLine("Tests")
    line.add(gs.TestResult("cls", "ok", gs.TestStatus.PASS, {}, 1.2, False))
    line.add_report("ya-test.html", "https://summary/ya-test.html")

    summary = gs.TestSummary()
    summary.add_line(line)

    out = tmp_path / "summary_env"
    gs.write_summary(summary, str(out))

    content = out.read_text()
    assert (
        "| TESTS | PASSED | ERRORS | FAILED | FAILED BUILD | SKIPPED | MUTED" in content
    )
    assert "[1](https://summary/ya-test.html)" in content
    assert "[^1]: All mute rules are defined" in content


def test_write_summary_json_keeps_counts_per_report(tmp_path: Path) -> None:
    line = gs.TestSummaryLine("Tests")
    line.add(gs.TestResult("cls", "ok", gs.TestStatus.PASS, {}, 1.2, False))
    line.add_report("ya-test.html", "https://summary/ya-test.html")

    summary = gs.TestSummary()
    summary.add_line(line)

    gs.write_summary_json(summary, str(tmp_path), build_failed_count=2)

    payload = json.loads((tmp_path / "summary.json").read_text())
    assert payload["aggregate_build_failed_count"] == 2
    assert payload["reports"][0]["counts"]["FAIL_BUILD"] == 0
    assert payload["reports"][0]["total"] == 1
    assert len(payload["reports"][0]["tests"]) == 1


def test_write_summary_json_normalizes_non_finite_elapsed(tmp_path: Path) -> None:
    line = gs.TestSummaryLine("Tests")
    line.add(gs.TestResult("cls", "nan", gs.TestStatus.PASS, {}, float("nan"), False))

    summary = gs.TestSummary()
    summary.add_line(line)

    gs.write_summary_json(summary, str(tmp_path))

    content = (tmp_path / "summary.json").read_text()
    assert "NaN" not in content

    payload = json.loads(content)
    assert payload["reports"][0]["tests"][0]["elapsed_seconds"] == 0.0


def test_parse_title_html_path_args_rejects_incomplete_triplet() -> None:
    try:
        gs.parse_title_html_path_args(["title", "out.html"])
    except ValueError as err:
        assert "Invalid argument count" in str(err)
    else:
        raise AssertionError("ValueError was expected")


def test_status_metadata_defines_orders_and_labels() -> None:
    assert gs.TestStatus.FAIL.label == "FAIL"
    assert gs.TestStatus.FAIL_BUILD.summary_header == "FAILED BUILD"
    assert gs.TestStatus.MUTE.report_anchor == "MUTE"
    assert gs.TestStatus.FAIL.is_failure is True
    assert gs.TestStatus.SKIP.is_failure is False

    assert gs.TestStatus.summary_table_order() == (
        gs.TestStatus.PASS,
        gs.TestStatus.ERROR,
        gs.TestStatus.FAIL,
        gs.TestStatus.FAIL_BUILD,
        gs.TestStatus.SKIP,
        gs.TestStatus.MUTE,
    )
    assert gs.TestStatus.html_report_order() == (
        gs.TestStatus.ERROR,
        gs.TestStatus.FAIL,
        gs.TestStatus.FAIL_BUILD,
        gs.TestStatus.SKIP,
        gs.TestStatus.MUTE,
        gs.TestStatus.PASS,
    )


def test_write_summary_renders_expected_table_row(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("BUILD_FAILED_COUNT", "0")
    line = gs.TestSummaryLine("Tests")
    line.add(gs.TestResult("cls", "ok", gs.TestStatus.PASS, {}, 1.0, False))
    line.add(gs.TestResult("cls", "bad", gs.TestStatus.FAIL, {}, 1.0, False))
    line.add(gs.TestResult("cls", "muted", gs.TestStatus.MUTE, {}, 1.0, False))
    line.add_report("ya-test.html", "https://summary/ya-test.html")

    summary = gs.TestSummary()
    summary.add_line(line)

    out = tmp_path / "summary_env"
    gs.write_summary(summary, str(out))
    content = out.read_text()

    assert (
        "| [3](https://summary/ya-test.html) | "
        "[1](https://summary/ya-test.html#PASS) | 0 | "
        "[1](https://summary/ya-test.html#FAIL) | 0 | 0 | "
        "[1](https://summary/ya-test.html#MUTE) |"
    ) in content


def test_write_summary_omits_fail_build_log_link(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("BUILD_FAILED_COUNT", "0")
    line = gs.TestSummaryLine("Tests")
    line.add(
        gs.TestResult(
            "cls",
            "build_failed",
            gs.TestStatus.FAIL_BUILD,
            {},
            1.0,
            False,
        )
    )
    line.add_report("ya-test.html", "https://summary/ya-test.html")

    summary = gs.TestSummary()
    summary.add_line(line)

    out = tmp_path / "summary_env"
    gs.write_summary(summary, str(out))
    content = out.read_text()

    assert "[1](https://summary/ya-test.html#FAIL_BUILD)" in content
    assert "https://summary/build_errors.html" not in content


def test_configure_failure_links_build_report_with_passing_tests(
    tmp_path: Path, mk_testcase, write_junit_xml
) -> None:
    report = tmp_path / "junit.xml"
    write_junit_xml(report, mk_testcase())
    summary = gs.gen_summary(
        "",
        str(tmp_path),
        [("Tests", "tests.html", str(report))],
        build_error_log_url="build_errors.html",
    )

    markdown = gs.render_summary_markdown(summary, build_failed_count=1)
    assert "[Build errors](build_errors.html)" in markdown
    assert "[1](build_errors.html)" in markdown
    assert summary.lines[0].test_count == summary.lines[0].passed == 1
