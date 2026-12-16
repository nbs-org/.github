#!/usr/bin/env python3
from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import math
import os
import re
import sys
from contextlib import contextmanager
from operator import attrgetter
from pathlib import Path
from typing import IO, Iterable, TypeAlias
from xml.etree import ElementTree as ET

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from ..helpers import setup_logger
from .junit_utils import get_property_value, iter_xml_files
from .report_status import TestStatus

LOGGER = logging.getLogger(__name__)
TitlePathTriplet: TypeAlias = tuple[str, str, str]
TitlePathPair: TypeAlias = tuple[str, str]
LogUrls: TypeAlias = dict[str, str]
SUMMARY_JSON_SCHEMA = "nbs-test-summary"
SUMMARY_JSON_SCHEMA_VERSION = 1
BUILD_ERROR_ANCHOR_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def build_error_anchor_id(value: str) -> str:
    return BUILD_ERROR_ANCHOR_RE.sub("-", value.strip()).strip("-") or "target"


def build_error_target_url(build_error_log_url: str, test: "TestResult") -> str:
    if not build_error_log_url or test.status != TestStatus.FAIL_BUILD:
        return ""
    return f"{build_error_log_url}#{build_error_anchor_id(test.classname)}"


def finite_elapsed_seconds(elapsed: float, classname: str, name: str) -> float:
    if math.isfinite(elapsed):
        return elapsed

    LOGGER.warning(
        "Non-finite elapsed time for %s::%s value=%r",
        classname,
        name,
        elapsed,
    )
    return 0.0


@contextmanager
def _summary_output_stream(summary_fn: str | None) -> Iterable[IO[str]]:
    if summary_fn:
        with open(summary_fn, "at") as fp:
            yield fp
        return

    yield sys.stdout


@dataclasses.dataclass
class TestResult:
    classname: str
    name: str
    status: TestStatus
    log_urls: LogUrls
    elapsed: float
    is_timed_out: bool

    @property
    def status_display(self) -> str:
        return self.status.label

    @property
    def elapsed_display(self) -> str:
        m, s = divmod(self.elapsed, 60)
        parts = []
        if m > 0:
            parts.append(f"{int(m)}m")
        parts.append(f"{s:.3f}s")
        return " ".join(parts)

    @property
    def full_name(self) -> str:
        return f"{self.classname}/{self.name}"

    @classmethod
    def from_junit(
        cls,
        testcase: ET.Element,
        testsuite: ET.Element | None = None,
    ) -> TestResult:
        classname = testcase.get("classname") or ""
        if not classname and testsuite is not None:
            classname = testsuite.get("name") or ""
        name = testcase.get("name") or ""
        is_timed_out = False

        if testcase.find("failure") is not None:
            status = TestStatus.FAIL
            text = testcase.find("failure").text
            if text is not None and "Killed by timeout" in text:
                LOGGER.info("%s, %s is_timed_out = True", classname, name)
                is_timed_out = True
            if text is not None and "skipped due to a failed build" in text:
                status = TestStatus.FAIL_BUILD
        elif testcase.find("error") is not None:
            status = TestStatus.ERROR
        elif get_property_value(testcase, "mute") is not None:
            status = TestStatus.MUTE
        elif testcase.find("skipped") is not None:
            status = TestStatus.SKIP
        else:
            status = TestStatus.PASS

        logs_directory = get_property_value(testcase, "url:logs_directory")
        if logs_directory is not None:
            logs_directory = f"{logs_directory}/index.html"

        log_urls: dict[str, str | None] = {
            "DIR": logs_directory,
            "Log": get_property_value(testcase, "url:Log"),
            "log": get_property_value(testcase, "url:log"),
            "stdout": get_property_value(testcase, "url:stdout"),
            "stderr": get_property_value(testcase, "url:stderr"),
            "backtrace": get_property_value(testcase, "url:backtrace"),
            "recipe_stderr": get_property_value(testcase, "url:recipe stderr"),
            "recipe_stdout": get_property_value(testcase, "url:recipe stdout"),
        }
        log_urls = {k: v for k, v in log_urls.items() if v}

        elapsed = testcase.get("time")

        try:
            elapsed = float(elapsed)
        except (TypeError, ValueError):
            LOGGER.warning(
                "Unable to cast elapsed time for %s::%s value=%r",
                classname,
                name,
                elapsed,
            )
            elapsed = 0.0
        else:
            elapsed = finite_elapsed_seconds(elapsed, classname, name)

        return cls(classname, name, status, log_urls, elapsed, is_timed_out)


class TestSummaryLine:
    def __init__(self, title: str):
        self.title = title
        self.tests: list[TestResult] = []
        self.is_failed = False
        self.report_fn: str | None = None
        self.report_url: str | None = None
        self.counter: dict[TestStatus, int] = {s: 0 for s in TestStatus}

    def add(self, test: TestResult) -> None:
        self.is_failed |= test.status.is_failure
        self.counter[test.status] += 1
        self.tests.append(test)

    def add_report(self, fn: str, url: str) -> None:
        self.report_fn = fn
        self.report_url = url

    @property
    def test_count(self) -> int:
        return len(self.tests)

    @property
    def passed(self) -> int:
        return self.counter[TestStatus.PASS]

    @property
    def errors(self) -> int:
        return self.counter[TestStatus.ERROR]

    @property
    def failed(self) -> int:
        return self.counter[TestStatus.FAIL]

    @property
    def failed_build(self) -> int:
        return self.counter[TestStatus.FAIL_BUILD]

    @property
    def skipped(self) -> int:
        return self.counter[TestStatus.SKIP]

    @property
    def muted(self) -> int:
        return self.counter[TestStatus.MUTE]

    def count(self, status: TestStatus) -> int:
        return self.counter[status]


class TestSummary:
    def __init__(self, build_error_log_url: str = ""):
        self.lines: list[TestSummaryLine] = []
        self.is_failed = False
        self.build_error_log_url = build_error_log_url

    def add_line(self, line: TestSummaryLine) -> None:
        self.is_failed |= line.is_failed
        self.lines.append(line)

    @property
    def is_empty(self) -> bool:
        return len(self.lines) == 0

    @staticmethod
    def render_line(items: Iterable[str]) -> str:
        return f"| {' | '.join(items)} |"

    def render(
        self,
        add_footnote: bool = False,
        build_failed_count: int = 0,
    ) -> list[str]:
        github_srv = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
        repo = os.environ.get("NBS_SOURCE_REPOSITORY") or os.environ.get(
            "GITHUB_REPOSITORY", "ydb-platform/nbs"
        )
        source_ref = os.environ.get("NBS_SOURCE_SHA") or "main"
        footnote_url = f"{github_srv}/{repo}/tree/{source_ref}/.github/config"

        footnote = (
            "[^1]"
            if add_footnote
            else f'<sup>[?]({footnote_url} "All mute rules are defined here")</sup>'
        )

        columns = ["TESTS"]
        for status in TestStatus.summary_table_order():
            if status == TestStatus.MUTE:
                columns.append(f"{status.summary_header}{footnote}")
            else:
                columns.append(status.summary_header)

        need_first_column = len(self.lines) > 1
        if need_first_column:
            columns.insert(0, "")

        result = [self.render_line(columns)]
        if self.build_error_log_url:
            result = ["", f"[Build errors]({self.build_error_log_url})", "", *result]

        if need_first_column:
            result.append(self.render_line([":---"] + ["---:"] * (len(columns) - 1)))
        else:
            result.append(self.render_line(["---:"] * len(columns)))

        for line in self.lines:
            report_url = line.report_url
            row = []
            if need_first_column:
                row.append(line.title)

            row.append(render_pm(line.test_count, report_url, 0))
            for status in TestStatus.summary_table_order():
                count = line.count(status)
                if status == TestStatus.FAIL_BUILD:
                    count = max(build_failed_count, count)
                status_url = (
                    f"{report_url}#{status.report_anchor}" if report_url else None
                )
                if status == TestStatus.FAIL_BUILD and not line.failed_build:
                    status_url = self.build_error_log_url or None
                cell = render_pm(count, status_url, 0)
                row.append(cell)
            result.append(self.render_line(row))

        if add_footnote:
            result.append("")
            result.append(f"[^1]: All mute rules are defined [here]({footnote_url}).")

        return result


def get_build_failed_count() -> int:
    try:
        return int(os.environ.get("BUILD_FAILED_COUNT", "0"))
    except ValueError:
        return 0


def render_pm(value: int, url: str | None, diff: int | None = None) -> str:
    if value and url:
        text = f"[{value}]({url})"
    else:
        text = str(value)

    if diff is not None and diff != 0:
        if diff < 0:
            sign = "-"
        else:
            sign = "+"

        text = f"{text} {sign}{abs(diff)}"

    return text


def render_summary_markdown(
    summary: TestSummary,
    *,
    add_footnote: bool = False,
    build_failed_count: int = 0,
) -> str:
    if summary.is_empty:
        return ""
    return "\n".join(
        summary.render(
            add_footnote=add_footnote,
            build_failed_count=build_failed_count,
        )
    )


def render_testlist_html(
    rows: list[TestResult],
    fn: str,
    summary_url: str,
    build_error_log_url: str = "",
    trace_report_url: str = "",
) -> None:
    templates_path = Path(__file__).with_name("templates")

    env = Environment(
        loader=FileSystemLoader(str(templates_path)), undefined=StrictUndefined
    )

    status_test: dict[TestStatus, list[TestResult]] = {}
    has_any_log: set[TestStatus] = set()

    for t in rows:
        status_test.setdefault(t.status, []).append(t)
        if any(t.log_urls.values()):
            has_any_log.add(t.status)

    for status in status_test.keys():
        status_test[status].sort(key=attrgetter("full_name"))

    status_order = list(TestStatus.html_report_order())
    status_order = [s for s in status_order if s in status_test]

    content = env.get_template("summary.html").render(
        status_order=status_order,
        tests=status_test,
        has_any_log=has_any_log,
        summary_url=summary_url,
        build_error_log_url=build_error_log_url,
        build_error_target_url=build_error_target_url,
        trace_report_url=trace_report_url,
    )

    with open(fn, "w") as fp:
        fp.write(content)


def write_summary(
    summary: TestSummary,
    summary_out_env_path: str = "",
) -> None:
    summary_fn = summary_out_env_path or os.environ.get("GITHUB_STEP_SUMMARY")

    with _summary_output_stream(summary_fn) as fp:
        if summary.is_empty:
            fp.write(
                ":red_circle: Test run completed, no test results found. Please check build logs."
            )
        else:
            for line in summary.render(
                add_footnote=True,
                build_failed_count=get_build_failed_count(),
            ):
                fp.write(f"{line}\n")

        fp.write("\n")


def write_summary_json(
    summary: TestSummary,
    summary_out_folder: str,
    build_failed_count: int = 0,
    *,
    job_id: int | None = None,
    elapsed_seconds: int | None = None,
    exit_code: int | None = None,
) -> None:
    payload = {
        "schema": SUMMARY_JSON_SCHEMA,
        "schema_version": SUMMARY_JSON_SCHEMA_VERSION,
        "aggregate_build_failed_count": build_failed_count,
        "job_id": job_id,
        "elapsed_seconds": elapsed_seconds,
        "exit_code": exit_code,
        "reports": [
            {
                "title": line.title,
                "report_url": line.report_url,
                "total": line.test_count,
                "counts": {
                    status.name: line.count(status)
                    for status in TestStatus.summary_table_order()
                },
                "tests": [
                    {
                        "classname": test.classname,
                        "name": test.name,
                        "full_name": test.full_name,
                        "status": test.status.name,
                        "status_label": test.status.label,
                        "elapsed_seconds": finite_elapsed_seconds(
                            test.elapsed,
                            test.classname,
                            test.name,
                        ),
                        "is_timed_out": test.is_timed_out,
                    }
                    for test in sorted(line.tests, key=attrgetter("full_name"))
                ],
            }
            for line in summary.lines
        ],
    }

    with open(os.path.join(summary_out_folder, "summary.json"), "w") as fp:
        json.dump(payload, fp, separators=(",", ":"), allow_nan=False)


def gen_summary(
    summary_url_prefix: str,
    summary_out_folder: str,
    paths: list[TitlePathTriplet],
    build_error_log_url: str = "",
    trace_report_url: str = "",
) -> TestSummary:
    summary = TestSummary(build_error_log_url)

    for title, html_fn, path in paths:
        summary_line = TestSummaryLine(title)

        for _fn, suite, case in iter_xml_files(path):
            test_result = TestResult.from_junit(case, suite)
            summary_line.add(test_result)

        if not summary_line.tests:
            continue

        report_url = f"{summary_url_prefix}{html_fn}"

        render_testlist_html(
            sorted(summary_line.tests, key=lambda x: x.full_name),
            os.path.join(summary_out_folder, html_fn),
            summary_url=summary_url_prefix,
            build_error_log_url=build_error_log_url,
            trace_report_url=trace_report_url,
        )
        summary_line.add_report(html_fn, report_url)
        summary.add_line(summary_line)

    return summary


def gen_summary_counts(paths: list[TitlePathPair]) -> TestSummary:
    summary = TestSummary()

    for title, path in paths:
        summary_line = TestSummaryLine(title)

        for _fn, suite, case in iter_xml_files(path):
            test_result = TestResult.from_junit(case, suite)
            summary_line.add(test_result)

        if not summary_line.tests:
            continue

        summary.add_line(summary_line)

    return summary


def parse_title_html_path_args(args: list[str]) -> list[TitlePathTriplet]:
    if len(args) % 3 != 0:
        raise ValueError("Invalid argument count")
    it = iter(args)
    return list(zip(it, it, it))


def generate_reports(
    paths: list[TitlePathTriplet],
    *,
    summary_out_path: str,
    summary_url_prefix: str,
    summary_out_env_path: str = "",
    test_exit_code: int | None = None,
    test_time: str = "0",
    build_error_log_url: str = "",
    trace_report_url: str = "",
) -> None:
    if not paths:
        return

    summary = gen_summary(
        summary_url_prefix,
        summary_out_path,
        paths,
        build_error_log_url=build_error_log_url,
        trace_report_url=trace_report_url,
    )
    write_summary(summary, summary_out_env_path)
    job_id = os.environ.get("GITHUB_JOB_ID", "")
    write_summary_json(
        summary,
        summary_out_path,
        build_failed_count=get_build_failed_count(),
        job_id=int(job_id) if job_id.isdecimal() else None,
        elapsed_seconds=int(test_time) if test_time.isdecimal() else None,
        exit_code=test_exit_code,
    )


def main() -> None:
    setup_logger(name=__name__, fmt="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--summary-out-path", required=True)
    parser.add_argument(
        "--summary-out-env-path",
        required=False,
        help="File to write out summary instead of GITHUB_STEP_SUMMARY",
        default="",
    )
    parser.add_argument("--summary-url-prefix", required=True)
    parser.add_argument("--test-exit-code", type=int)
    parser.add_argument("--test-time", default="0", required=False)
    parser.add_argument("--build-error-log-url", default="", required=False)
    parser.add_argument("--trace-report-url", default="", required=False)
    parser.add_argument("args", nargs="*", metavar="TITLE html_out path")
    options = vars(parser.parse_args())
    try:
        paths = parse_title_html_path_args(options.pop("args"))
    except ValueError as error:
        LOGGER.error(str(error))
        raise SystemExit(-1) from error
    generate_reports(paths, **options)


if __name__ == "__main__":
    main()
