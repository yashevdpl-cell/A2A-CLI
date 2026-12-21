import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

import coordinator
import providers


class CoordinatorTests(unittest.TestCase):
    def test_atomic_write_json_no_bom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "sub" / "data.json"
            coordinator.atomic_write_json(target, {"ok": True, "count": 2}, indent=2)
            raw = target.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
            self.assertEqual(json.loads(raw.decode("utf-8")), {"ok": True, "count": 2})
            leftovers = [p for p in target.parent.iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(leftovers, [])

    def test_preflight_catches_syntax_and_json_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
            (root / "bad.json").write_text("{invalid json", encoding="utf-8")
            (root / "good.py").write_text("x = 1\n", encoding="utf-8")

            issues = coordinator.run_preflight_checks(root)
            files = {item["file"] for item in issues}
            self.assertEqual(files, {"bad.py", "bad.json"})

    def test_severity_gate_auto_approves_low_only(self) -> None:
        audit = {
            "verdict": "changes_requested",
            "summary": "Minor nits.",
            "tests_run": {
                "command": "pytest",
                "exit_code": 0,
                "executed": 3,
                "passed": 3,
                "failed": 0,
                "notes": "",
            },
            "issues": [
                {
                    "severity": "low",
                    "file": "app.py",
                    "line": 10,
                    "description": "Docstring formatting",
                    "suggested_fix": "Tidy docstring",
                }
            ],
        }
        verdict, blocking, warnings = coordinator.apply_severity_gate(
            audit, ["critical", "high", "medium"]
        )
        self.assertEqual(verdict, "approved")
        self.assertEqual(blocking, 0)
        self.assertEqual(warnings, 1)

    def test_severity_gate_requires_test_execution_evidence(self) -> None:
        bad_cases = [
            {"command": "", "exit_code": 0, "executed": 1, "passed": 1, "failed": 0, "notes": ""},
            {"command": "unspecified", "exit_code": 0, "executed": 1, "passed": 1, "failed": 0, "notes": ""},
            {"command": "pytest", "exit_code": 1, "executed": 1, "passed": 1, "failed": 0, "notes": ""},
            {"command": "pytest", "exit_code": 0, "executed": 0, "passed": 0, "failed": 0, "notes": ""},
            {"command": "pytest", "exit_code": 0, "executed": 2, "passed": 1, "failed": 1, "notes": ""},
        ]
        for tr in bad_cases:
            audit = {
                "verdict": "approved",
                "summary": "Claimed approved.",
                "tests_run": tr,
                "issues": [],
            }
            verdict, blocking, _ = coordinator.apply_severity_gate(
                audit, ["critical", "high", "medium"]
            )
            self.assertEqual(verdict, "changes_requested", msg=f"Failed for {tr}")
            self.assertGreaterEqual(blocking, 1)

    def test_sha256_snapshots_detect_added_modified_deleted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wf = root / ".workflow"
            wf.mkdir(parents=True, exist_ok=True)
            (root / "a.py").write_text("print('a')\n", encoding="utf-8")
            (root / "b.py").write_text("print('b')\n", encoding="utf-8")

            snap1 = coordinator.compute_file_snapshot(root)
            self.assertEqual(len(snap1["a.py"]), 64)
            coordinator.save_file_snapshot(root, wf)

            (root / "a.py").write_text("print('a2')\n", encoding="utf-8")
            (root / "b.py").unlink()
            (root / "c.py").write_text("print('c')\n", encoding="utf-8")

            changes = coordinator.get_file_changes(root, wf)
            self.assertEqual(changes["added"], ["c.py"])
            self.assertEqual(changes["modified"], ["a.py"])
            self.assertEqual(changes["deleted"], ["b.py"])

            prompt = coordinator.build_codex_prompt(
                root, wf, 2, dict(coordinator.DEFAULT_PROJECT_CONFIG), interactive=False
            )
            self.assertIn("deleted: b.py", prompt)

    def test_source_integrity_blocks_modified_source_allows_generated_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wf = root / ".workflow"
            coordinator.ensure_workflow_files(wf)
            (root / "app.py").write_text("x = 1\n", encoding="utf-8")
            pre_snap = coordinator.compute_file_snapshot(root)

            # Writing inside .workflow/generated_tests/ is allowed
            (wf / "generated_tests" / "test_app.py").write_text("assert True\n", encoding="utf-8")
            self.assertEqual(coordinator.verify_source_unmodified(root, pre_snap), [])

            # Modifying app.py is blocked
            (root / "app.py").write_text("x = 2\n", encoding="utf-8")
            orig_stats = coordinator.STATS_PATH
            coordinator.STATS_PATH = root / "stats.jsonl"
            try:
                res = coordinator.finalize_audit_outputs(
                    root,
                    wf,
                    {
                        "verdict": "approved",
                        "summary": "Looks good.",
                        "tests_run": {
                            "command": "python -B -m unittest",
                            "exit_code": 0,
                            "executed": 1,
                            "passed": 1,
                            "failed": 0,
                            "notes": "",
                        },
                        "issues": [],
                    },
                    iteration=1,
                    duration_sec=0.1,
                    source="mock",
                    mock=True,
                    pre_review_snapshot=pre_snap,
                )
            finally:
                coordinator.STATS_PATH = orig_stats
            self.assertEqual(res["verdict"], "changes_requested")
            self.assertGreaterEqual(res["issue_count"], 1)

    def test_strict_audit_and_config_validation_and_no_dangerous_bypass(self) -> None:
        with self.assertRaises(RuntimeError):
            coordinator.validate_audit_report(
                {
                    "verdict": "approved",
                    "summary": "Missing exit_code",
                    "tests_run": {"command": "pytest", "passed": 1, "failed": 0, "notes": ""},
                    "issues": [],
                }
            )
        with self.assertRaises(RuntimeError):
            coordinator.validate_audit_report(
                {
                    "verdict": "approved",
                    "summary": "Bad severity",
                    "tests_run": {
                        "command": "pytest",
                        "exit_code": 0,
                        "executed": 1,
                        "passed": 1,
                        "failed": 0,
                        "notes": "",
                    },
                    "issues": [
                        {
                            "severity": "extreme",
                            "file": "a.py",
                            "line": 1,
                            "description": "x",
                            "suggested_fix": "y",
                        }
                    ],
                }
            )

        with self.assertRaises(ValueError):
            coordinator.validate_config_dict({"max_iterations": True}, strict=True)
        with self.assertRaises(ValueError):
            coordinator.validate_config_dict({"timeout": 0}, strict=True)
        with self.assertRaises(ValueError):
            coordinator.validate_config_dict({"block_on_severities": []}, strict=True)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wf = root / ".workflow"
            wf.mkdir(parents=True, exist_ok=True)
            (wf / "config.json").write_text(
                json.dumps({"max_iterations": True, "timeout": -10, "reviewer_profile": "bad"}),
                encoding="utf-8",
            )
            loaded = coordinator.load_project_config(wf)
            self.assertEqual(loaded["max_iterations"], 0)
            self.assertEqual(loaded["timeout"], 600)
            self.assertEqual(loaded["reviewer_profile"], "default")

            req_path = wf / "requirement.md"
            req_path.write_text("# Req\n", encoding="utf-8")
            with mock.patch.object(coordinator, "run_cli") as mocked_cli:
                coordinator.generate_requirement_md("agy", "Build app", req_path, root, 60)
                coordinator.run_developer_step("agy", ".workflow/requirement.md", ".workflow/audit.md", root, 1, 60)
                for call in mocked_cli.call_args_list:
                    cmd = call.args[0]
                    self.assertNotIn("--dangerously-skip-permissions", cmd)

    def test_severity_gate_blocks_approved_on_failed_tests_or_blocking_issues(self) -> None:
        failed_audit = {
            "verdict": "approved",
            "summary": "Claimed approved.",
            "tests_run": {
                "command": "unittest",
                "exit_code": 1,
                "executed": 3,
                "passed": 2,
                "failed": 1,
                "notes": "",
            },
            "issues": [],
        }
        verdict, blocking, _ = coordinator.apply_severity_gate(
            failed_audit, ["critical", "high", "medium"]
        )
        self.assertEqual(verdict, "changes_requested")
        self.assertEqual(blocking, 1)

        issue_audit = {
            "verdict": "approved",
            "summary": "Claimed approved with high issue.",
            "tests_run": {
                "command": "unittest",
                "exit_code": 0,
                "executed": 3,
                "passed": 3,
                "failed": 0,
                "notes": "",
            },
            "issues": [
                {
                    "severity": "high",
                    "file": "app.py",
                    "line": 5,
                    "description": "SQL injection risk",
                    "suggested_fix": "Use parameterized queries",
                }
            ],
        }
        verdict2, blocking2, _ = coordinator.apply_severity_gate(
            issue_audit, ["critical", "high", "medium"]
        )
        self.assertEqual(verdict2, "changes_requested")
        self.assertEqual(blocking2, 1)

    def test_build_codex_prompt_separates_generated_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wf = root / ".workflow"
            wf.mkdir(parents=True, exist_ok=True)
            prompt = coordinator.build_codex_prompt(
                root, wf, 1, dict(coordinator.DEFAULT_PROJECT_CONFIG), interactive=False
            )
            self.assertIn(".workflow/generated_tests/", prompt)
            self.assertIn("Do NOT modify any application source files", prompt)
            self.assertIn("existing project tests and the newly generated tests", prompt)
            self.assertIn("cosmetic/UI nitpicks", prompt)
            self.assertIn("headlessly", prompt)
            self.assertIn("needs_user_input", prompt)

    def test_finalize_audit_outputs_and_delta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wf = root / ".workflow"
            orig_stats = coordinator.STATS_PATH
            coordinator.STATS_PATH = root / "stats.jsonl"
            try:
                issue_a = {
                    "severity": "high",
                    "file": "a.py",
                    "line": 1,
                    "description": "Bug A",
                    "suggested_fix": "Fix A",
                }
                issue_b = {
                    "severity": "medium",
                    "file": "b.py",
                    "line": 2,
                    "description": "Bug B",
                    "suggested_fix": "Fix B",
                }
                res1 = coordinator.finalize_audit_outputs(
                    root,
                    wf,
                    {
                        "verdict": "changes_requested",
                        "summary": "Iter 1",
                        "tests_run": {
                            "command": "unittest",
                            "exit_code": 1,
                            "executed": 2,
                            "passed": 0,
                            "failed": 2,
                            "notes": "",
                        },
                        "issues": [issue_a, issue_b],
                    },
                    iteration=1,
                    duration_sec=0.5,
                    source="mock",
                    mock=True,
                )
                self.assertEqual(res1["issue_count"], 2)

                res2 = coordinator.finalize_audit_outputs(
                    root,
                    wf,
                    {
                        "verdict": "changes_requested",
                        "summary": "Iter 2",
                        "tests_run": {
                            "command": "unittest",
                            "exit_code": 1,
                            "executed": 2,
                            "passed": 1,
                            "failed": 1,
                            "notes": "",
                        },
                        "issues": [issue_a],
                    },
                    iteration=2,
                    duration_sec=0.4,
                    source="mock",
                    mock=True,
                )
                self.assertEqual(res2["repeated_count"], 1)
                self.assertEqual(res2["resolved_count"], 1)
                self.assertTrue((wf / "audit.md").exists())
                self.assertTrue((wf / "history" / "audit_iter_2.json").exists())
            finally:
                coordinator.STATS_PATH = orig_stats

    def test_parse_config_value_validation(self) -> None:
        self.assertEqual(coordinator.parse_config_value("max_iterations", "5"), 5)
        self.assertEqual(coordinator.parse_config_value("max_iterations", "0"), 0)
        self.assertEqual(coordinator.parse_config_value("max_iterations", "dynamic"), 0)
        self.assertEqual(coordinator.parse_config_value("preflight_checks", "false"), False)
        self.assertEqual(
            coordinator.parse_config_value("block_on_severities", "critical, high"),
            ["critical", "high"],
        )
        self.assertEqual(coordinator.parse_config_value("reviewer_profile", "QA"), "qa")
        with self.assertRaises(ValueError):
            coordinator.parse_config_value("max_iterations", "-1")
        with self.assertRaises(ValueError):
            coordinator.parse_config_value("reviewer_profile", "unknown")

    def test_extract_audit_from_text_and_stdout_fallback(self) -> None:
        inner_audit = {
            "verdict": "approved",
            "summary": "All tests pass.",
            "tests_run": {
                "command": "python -B -m unittest",
                "exit_code": 0,
                "executed": 3,
                "passed": 3,
                "failed": 0,
                "notes": "",
            },
            "issues": [],
        }
        import json as _json

        # 1. Agy/Gemini-style JSON envelope {"response": "..."}
        envelope = _json.dumps({"response": f"Here is the audit:\n```json\n{_json.dumps(inner_audit)}\n```"})
        parsed = coordinator.extract_audit_from_text(envelope)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["verdict"], "approved")

        # 2. KiloCode/NDJSON-style {"part": {"text": ...}}
        ndjson = "\n".join([
            _json.dumps({"type": "status", "msg": "running"}),
            _json.dumps({"type": "text", "part": {"text": _json.dumps(inner_audit)}}),
        ])
        parsed_ndjson = coordinator.extract_audit_from_text(ndjson)
        self.assertIsNotNone(parsed_ndjson)
        self.assertEqual(parsed_ndjson["tests_run"]["passed"], 3)

        # 3. load_and_validate_audit falls back to stdout and persists report_path
        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "audit_report.json"
            self.assertFalse(report_path.exists())
            loaded = coordinator.load_and_validate_audit(report_path, fallback_stdout=envelope)
            self.assertEqual(loaded["verdict"], "approved")
            self.assertTrue(report_path.exists())

    def test_lifecycle_state_source_backup_restore_and_transcript_extract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wf = root / ".workflow"
            coordinator.ensure_workflow_files(wf)
            app_file = root / "app.py"
            app_file.write_text("x = 1\n", encoding="utf-8")

            st = coordinator.transition_session_state(
                wf, coordinator.STATE_REVIEW_PENDING, iteration=1, request_id="req-abc"
            )
            self.assertEqual(st["state"], "REVIEW_PENDING")
            self.assertEqual(coordinator.load_session_state(wf)["request_id"], "req-abc")

            pre_snap = coordinator.compute_file_snapshot(root)
            coordinator.backup_pre_review_files(root, wf, pre_snap)

            # Simulate buggy Reviewer modifying app.py and creating stray.py
            app_file.write_text("x = 999\n", encoding="utf-8")
            stray = root / "stray.py"
            stray.write_text("evil = True\n", encoding="utf-8")

            orig_stats = coordinator.STATS_PATH
            coordinator.STATS_PATH = root / "stats.jsonl"
            try:
                res = coordinator.finalize_audit_outputs(
                    root,
                    wf,
                    {
                        "verdict": "approved",
                        "summary": "Looks good.",
                        "tests_run": {
                            "command": "python -B -m unittest",
                            "exit_code": 0,
                            "executed": 1,
                            "passed": 1,
                            "failed": 0,
                            "notes": "",
                        },
                        "issues": [],
                    },
                    iteration=1,
                    duration_sec=0.1,
                    source="mock",
                    mock=True,
                    pre_review_snapshot=pre_snap,
                )
            finally:
                coordinator.STATS_PATH = orig_stats

            self.assertEqual(res["verdict"], "changes_requested")
            self.assertEqual(app_file.read_text(encoding="utf-8"), "x = 1\n")
            self.assertFalse(stray.exists())
            self.assertFalse((wf / ".pre_review_backup").exists())

            # Copilot JSONL transcript extraction
            ev_path = root / "events.jsonl"
            ev_path.write_text(
                "\n".join([
                    json.dumps({"type": "session.start", "data": {}}),
                    json.dumps({"type": "assistant.message", "data": {"content": "Final review output"}}),
                ]),
                encoding="utf-8",
            )
            self.assertEqual(
                coordinator.extract_assistant_text_from_transcript(ev_path),
                "Final review output",
            )

    def test_skipped_math_host_verification_external_backup_timeout_and_zero_change_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wf = root / ".workflow"
            wf.mkdir(parents=True, exist_ok=True)
            (wf / "requirement.md").write_text("# App\nBuild app.\n", encoding="utf-8")
            app_file = root / "app.py"
            app_file.write_text("def val():\n    return 1\n", encoding="utf-8")

            # 1. Valid skipped math passes; mismatch rejected
            valid_rep = {
                "verdict": "approved",
                "summary": "Pass with 1 skipped",
                "tests_run": {
                    "command": "pytest",
                    "exit_code": 0,
                    "executed": 5,
                    "passed": 4,
                    "failed": 0,
                    "skipped": 1,
                    "notes": "",
                },
                "issues": [],
            }
            ok_valid, _ = coordinator.has_valid_test_evidence(valid_rep["tests_run"])
            self.assertTrue(ok_valid)
            validated = coordinator.validate_audit_report(valid_rep)
            self.assertEqual(validated["tests_run"]["skipped"], 1)

            bad_math = json.loads(json.dumps(valid_rep))
            bad_math["tests_run"]["skipped"] = 2  # 4 + 0 + 2 != 5
            ok_bad, bad_reason = coordinator.has_valid_test_evidence(bad_math["tests_run"])
            self.assertFalse(ok_bad)
            self.assertIn("skipped", bad_reason)

            bad_neg = json.loads(json.dumps(valid_rep))
            bad_neg["tests_run"]["skipped"] = -1
            with self.assertRaises(RuntimeError):
                coordinator.validate_audit_report(bad_neg)

            # 2. External backup resists local .pre_review_snapshot.json tampering
            req_id = "req-tamper-1"
            pre_snap = coordinator.compute_file_snapshot(root)
            coordinator.backup_pre_review_files(root, wf, pre_snap, request_id=req_id)
            local_snap_file = wf / ".pre_review_snapshot.json"
            if local_snap_file.exists():
                local_snap_file.write_text(json.dumps({"app.py": "fake"}), encoding="utf-8")
            self.assertFalse((wf / ".pre_review_backup").exists())
            app_file.write_text("def val():\n    return 999\n", encoding="utf-8")
            rogue = root / "rogue.py"
            rogue.write_text("bad = 1\n", encoding="utf-8")

            restored = coordinator.restore_source_violations(root, wf, {"app.py": "fake"}, request_id=req_id)
            self.assertTrue(any(i.get("file") == "app.py" for i in restored))
            self.assertTrue(any("host-protected snapshot" in i.get("description", "") for i in restored))
            self.assertEqual(app_file.read_text(encoding="utf-8"), "def val():\n    return 1\n")
            self.assertFalse(rogue.exists())

            # 3. Host test_command verification overrides fake Reviewer approval
            orig_stats = coordinator.STATS_PATH
            coordinator.STATS_PATH = root / "stats.jsonl"
            try:
                coordinator.atomic_write_json(
                    wf / "config.json",
                    {"test_command": f'"{sys.executable}" -c "import sys; sys.exit(1)"'},
                )
                out_fail = coordinator.finalize_audit_outputs(
                    root,
                    wf,
                    {
                        "verdict": "approved",
                        "summary": "Self-reported ok",
                        "tests_run": {
                            "command": "python -B -m unittest",
                            "exit_code": 0,
                            "executed": 2,
                            "passed": 2,
                            "failed": 0,
                            "notes": "",
                        },
                        "issues": [],
                    },
                    iteration=1,
                    duration_sec=0.1,
                    source="live",
                    mock=False,
                    request_id="host-fail-1",
                )
                self.assertEqual(out_fail["verdict"], "changes_requested")
                rep_fail = json.loads((wf / "audit_report.json").read_text(encoding="utf-8"))
                self.assertTrue(
                    any("Host test_command" in i.get("description", "") for i in rep_fail.get("issues", []))
                )

                # Passing host test_command preserves approval
                coordinator.atomic_write_json(
                    wf / "config.json",
                    {"test_command": f'"{sys.executable}" -c "import sys; sys.exit(0)"'},
                )
                out_ok = coordinator.finalize_audit_outputs(
                    root,
                    wf,
                    {
                        "verdict": "approved",
                        "summary": "All pass",
                        "tests_run": {
                            "command": "python -B -m unittest",
                            "exit_code": 0,
                            "executed": 2,
                            "passed": 2,
                            "failed": 0,
                            "notes": "",
                        },
                        "issues": [],
                    },
                    iteration=2,
                    duration_sec=0.1,
                    source="live",
                    mock=False,
                    request_id="host-ok-2",
                )
                self.assertEqual(out_ok["verdict"], "approved")
                rep_ok = json.loads((wf / "audit_report.json").read_text(encoding="utf-8"))
                self.assertEqual(rep_ok.get("iteration"), 2)
                self.assertEqual(rep_ok.get("request_id"), "host-ok-2")
            finally:
                coordinator.STATS_PATH = orig_stats

            # 4. run_cli timeout enforcement & process-tree termination
            t0 = time.time()
            with self.assertRaises(RuntimeError) as to_ctx:
                coordinator.run_cli(
                    [sys.executable, "-c", "import time; time.sleep(30)"],
                    cwd=root,
                    timeout=1,
                    label="SilentHang",
                )
            elapsed = time.time() - t0
            self.assertIn("timed out after 1s", str(to_ctx.exception))
            self.assertLess(elapsed, 12.0)
            self.assertFalse((wf / ".active_pid.json").exists())

            # 5. coordinator.main zero-change Developer guard on iter > 1 (max_iterations=0)
            dev_calls = 0

            def fake_dev(*args, **kwargs):
                nonlocal dev_calls
                dev_calls += 1
                if dev_calls == 1:
                    app_file.write_text("def val():\n    return 2\n", encoding="utf-8")
                return 0

            with (
                mock.patch.object(
                    coordinator,
                    "resolve_role_runtime",
                    side_effect=[
                        (providers.CodexAdapter(), "codex.exe", {"cli": "codex", "executable": "codex.exe", "model": "", "reasoning_effort": ""}),
                        (providers.AgyAdapter(), "agy.exe", {"cli": "agy", "executable": "agy.exe", "model": "", "reasoning_effort": ""}),
                    ],
                ),
                mock.patch.object(coordinator, "run_developer_step", side_effect=fake_dev),
                mock.patch.object(
                    coordinator,
                    "run_reviewer_step",
                    side_effect=lambda *a, **kw: (
                        {
                            "verdict": "changes_requested",
                            "summary": "Fix bug",
                            "tests_run": {
                                "command": "pytest",
                                "exit_code": 1,
                                "executed": 1,
                                "passed": 0,
                                "failed": 1,
                                "notes": "",
                            },
                            "issues": [
                                {
                                    "severity": "high",
                                    "file": "app.py",
                                    "line": 1,
                                    "description": "Bug",
                                    "suggested_fix": "Fix",
                                }
                            ],
                        },
                        coordinator.compute_file_snapshot(root),
                    ),
                ),
            ):
                rc_zero = coordinator.main(["--workdir", str(root), "--requirement", str(wf / "requirement.md"), "--max-iterations", "0"])
            self.assertEqual(rc_zero, 2)
            self.assertEqual(dev_calls, 2)

    def test_cleanup_approved_workflow_only_runs_when_approved(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wf = root / ".workflow"
            (wf / "history").mkdir(parents=True, exist_ok=True)
            (wf / "generated_tests").mkdir(parents=True, exist_ok=True)
            (wf / ".pre_review_backup").mkdir(parents=True, exist_ok=True)

            important = [
                "config.json",
                "requirement.md",
                "audit.md",
            ]
            scratch = [
                "audit_report.json",
                ".last_reviewed_snapshot.json",
                ".review_pending",
                ".review_request.json",
                ".review_done_abc.json",
                ".hook_state.json",
                ".stop_requested",
                ".watcher_heartbeat",
                ".active_pid.json",
                ".review_task_prompt.md",
                ".dev_feedback_prompt.md",
                "audit_schema.json",
            ]
            for name in important + scratch + [".final_approved"]:
                (wf / name).write_text("{}\n", encoding="utf-8")
            (wf / "history" / "audit_iter_1.json").write_text("{}", encoding="utf-8")
            (wf / "generated_tests" / "test_x.py").write_text("assert True\n", encoding="utf-8")

            # Must NOT delete anything while state is not APPROVED
            coordinator.transition_session_state(wf, coordinator.STATE_CHANGES_REQUESTED, iteration=1)
            self.assertEqual(coordinator.cleanup_approved_workflow(root), 0)
            for name in scratch:
                self.assertTrue((wf / name).exists(), f"{name} should stay before approval")
            self.assertTrue((wf / "history").exists())
            self.assertTrue((wf / "generated_tests").exists())

            # When APPROVED with keep_final_approved=True, scratch removed but .final_approved and session_state.json stay
            coordinator.transition_session_state(wf, coordinator.STATE_APPROVED, iteration=1)
            removed = coordinator.cleanup_approved_workflow(root, keep_final_approved=True)
            self.assertGreater(removed, 0)
            self.assertTrue((wf / ".final_approved").exists())
            self.assertTrue((wf / "session_state.json").exists())
            for name in important:
                self.assertTrue((wf / name).exists(), f"{name} must be preserved")
            for name in scratch:
                self.assertFalse((wf / name).exists(), f"{name} should be removed after approval")
            self.assertFalse((wf / "history").exists())
            self.assertFalse((wf / "generated_tests").exists())
            self.assertFalse((wf / ".pre_review_backup").exists())

            # When keep_final_approved=False, .final_approved and session_state.json are also cleaned
            coordinator.cleanup_approved_workflow(root, keep_final_approved=False)
            self.assertFalse((wf / ".final_approved").exists())
            self.assertFalse((wf / "session_state.json").exists())
            for name in important:
                self.assertTrue((wf / name).exists(), f"{name} must remain after final cleanup")

    def test_reset_workflow_clears_stuck_state_and_preserves_config(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wf = root / ".workflow"
            (wf / "history").mkdir(parents=True, exist_ok=True)
            (wf / "generated_tests").mkdir(parents=True, exist_ok=True)
            for name in (
                "config.json",
                "requirement.md",
                "audit.md",
                "audit_report.json",
                "session_state.json",
                ".last_reviewed_snapshot.json",
                ".review_pending",
            ):
                (wf / name).write_text("{}\n", encoding="utf-8")
            (wf / "history" / "audit_iter_1.json").write_text("{}", encoding="utf-8")
            (wf / "generated_tests" / "test_x.py").write_text("assert True\n", encoding="utf-8")

            summary = coordinator.reset_workflow(root)
            self.assertTrue(summary["ok"])
            self.assertGreater(summary["removed"], 0)
            self.assertEqual(summary["preserved"], ["config.json"])
            self.assertTrue((wf / "config.json").exists())
            for gone in (
                "requirement.md",
                "audit.md",
                "audit_report.json",
                "session_state.json",
                ".last_reviewed_snapshot.json",
                ".review_pending",
                "history",
                "generated_tests",
            ):
                self.assertFalse((wf / gone).exists(), f"{gone} must be removed on reset")


if __name__ == "__main__":
    unittest.main()
