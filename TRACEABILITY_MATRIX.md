# SteelSight Detection: Requirements Traceability Matrix

Traces each requirement the detection desktop app must meet to its design, code and tests, and back again.

| Field | Value |
|---|---|
| **Code baseline** | `101fe27`, branch `refactor/python-packages` |
| **Date** | 13/12/2026 |
| **Requirements source** | Report 3 (SRS), version 6 DRAFT, last change 11/12/2026. Report 5 tests against the same version |
| **Scope** | This repository only. Rules enforced by the web app are listed in [section 8](#8-srs-rules-outside-this-repository) and traced in the ERP repo's `04_testing/SRS-TRACEABILITY.md` |
| **Test run** | 13/12/2026, Windows, Python 3.10: **173 of 173 passed** on code defaults; **171 of 173** with this machine's `data/settings.json` (see [G-12](#2-gaps-and-deviations)) |

**Status values**

| Status | Meaning |
|---|---|
| **Covered** | The code does it, and an automated test checks it |
| **Partial** | Part of the rule is missing in the code, or the tests check only part of it |
| **Untested** | The code does it, but no automated test checks it |
| **Deviates** | The code does something different from the SRS |
| **Missing** | Not found in the code |
| **Manual** | Can only be proven by measuring on site; no result is recorded in this repo |

Test references are `file::test` under `tests/`. "Integration check" means `tests/erp_integration_check.py`, which needs a PostgreSQL with the ERP migrations. It was **not** re-run for this document; Report 5 records 22 of 22 on 11/12/2026.

## 1. Summary

| Group | Rows | Covered | Partial | Untested | Deviates | Missing | Manual |
|---|---:|---:|---:|---:|---:|---:|---:|
| Business rules | 24 | 12 | 6 | 1 | 5 | 0 | 0 |
| Desktop functions | 10 | 2 | 3 | 2 | 3 | 0 | 0 |
| Change requests | 9 | 5 | 1 | 1 | 2 | 0 | 0 |
| Non-functional requirements | 25 | 4 | 9 | 4 | 1 | 3 | 4 |
| **Total** | **68** | **23** | **19** | **8** | **11** | **3** | **4** |

Groups overlap: a change request often restates a business rule, so one gap can appear in several rows. All 168 test functions (173 cases with parameters) are traced to a requirement or listed in [section 6.1](#61-code-with-no-srs-requirement).

## 2. Gaps and deviations

Most important first. "Verified" says how each was confirmed.

| ID | Requirement | What the code does | Verified | Suggested action |
|---|---|---|---|---|
| **G-01** | BR-73, 3.2.29 | Staff login is bypassed: `auth_guard` returns before the login check, so Settings opens without a password. Only the launch token protects the app. Deliberate for the demo (ADR-114) | Code | Restore the check before delivery |
| **G-02** | BR-45, CR-06 | A person missing both items gets **two** violations (`NO_HARD_HAT` and `NO_VEST`), not one `NO_HARD_HAT_AND_VEST`. If HSE confirms both, the worker loses 10 points instead of 5. Deliberate in the code, but the SRS marks CR-06 as done | Code and `test_safety.py::test_both_missing_is_two_violations` | Team decision: change the code or the SRS |
| **G-03** | BR-29, BR-77 | Someone who checks in **more than 5 minutes late** can check out before the shift ends without a leave early request. The check-in isn't tied to the shift, so the scanner never looks at the shift end | Ran `ScannerMonitor.decide`: checked in 3 min late, a 09:00 scan waits; 10 min late, the same scan checks out | Fix: match the open visit to its shift, not to the check-in window |
| **G-04** | BR-42, CR-24 | Every PPE camera speaks reminders, including CAM-03 and CAM-04. The SRS wants speech only at CAM-02, and marks CR-24 as done | Code: `Engine.start` gives the speaker to every non-gate camera | Add a per-camera speech setting |
| **G-05** | BR-55 | The violation sentence is "Cảnh báo! {tên hoặc Có người} không đội mũ bảo hộ tại {khu vực}", not "Phát hiện thiếu …". It also says the suggested person's name aloud before HSE has confirmed it | Code and `test_safety.py::test_reminder_comes_fast_and_only_once_then_violation_at_10s` | Team decision; BR-SAF-006 and FR-7.1 still say "never a person" |
| **G-06** | BR-76, PR-03 | Gate photos are never deleted; only violation evidence is. The cleanup also doesn't check whether a photo has been sent to the cloud first | Code | Extend `purge_old_evidence` |
| **G-07** | BR-75, RE-03 | A camera shows Offline when a read fails, not after 10 seconds without a frame. A read that hangs can keep it Online longer | Code | Use the age of the last frame |
| **G-08** | BR-09, 3.2.30 | An enrolment photo with several faces is accepted using the largest face. The SRS requires FAILED, "More than one face" | Code | Count the faces before embedding |
| **G-09** | SE-05, CI-01 | Camera and SMTP passwords are plain text in `cameras.json` and `settings.json`, and `/api/cameras` returns RTSP addresses with their passwords. The SRS asks for an encrypted settings file | Code | Encrypt the files and mask the address |
| **G-10** | MA-04, MA-05 | No log files with a level and event ID (the app prints to the console), and no CI configuration in this repo | Code | Add logging and a CI job for `pytest` |
| **G-11** | RE-04 | Nothing starts the app after a Windows restart | Searched the setup and start scripts | Add a startup task |
| **G-12** | BR-29, BR-42, BR-43 | This machine's settings differ from the SRS: reminder 5 s (SRS 1.5), vest 7 s (SRS 3), rescan 120 s (SRS 300). This is also why 2 tests fail here; Report 5 logs it as DEF-08 | Test run with and without the file | Reset the values before a demo; make the tests ignore the local file |
| **G-13** | Documents | 44 test cases in `04_testing/` name tests that no longer exist, mostly from the removed vest numbers, and `DETECTION-MODULE-MAP.md` still describes one violation for both items | Script | Update; see [section 7](#7-stale-references-in-the-test-specs) |

**Implemented but with no automated test** (the most useful tests to add): duplicate-face refusal (BR-12), evidence cleanup and disk warning (BR-76), the "2 matches 1 second apart" vote (BR-28, only the setting values are tested), and the settings, history and gate log pages.

## 3. Business rules

Design IDs: `BR-XXX-nnn` are in `02_design/DETECTION-MODULE-MAP.md`, `ADR-nnn` in `02_design/adr/`, `FR-n` and `INT-n` in `docs/REQUIREMENTS_SPECIFICATION.md`.

### 3.1 Identity and attendance

| SRS | Requirement | Design | Code | Tests | Status |
|---|---|---|---|---|---|
| BR-07 | Face data of a deleted account is erased (local copy) | BR-SYN-012, ADR-117 | `people/identity.py` `GalleryCache.save`; `web/state.py` `_gallery_from_erp` | `test_gallery_cache.py::test_each_sync_replaces_the_copy_so_erased_workers_disappear` | Covered |
| BR-09 | A face photo has exactly one face | FR-5.1 | `people/faceid.py` `embed_photo`, `largest_face` | None | Deviates (G-08) |
| BR-12 | A face matching another person at 0.45 or more is FAILED | FR-5.2 | `people/faceid.py` `embed_photo`; `erp/sync.py` `process_enrolments` | None | Untested |
| BR-27 | Only the attendance camera records attendance | BR-IDG-007, ADR-106 | `web/state.py` `_make_gate`; `engine.py` `_process` | `test_engine_flow.py::test_gate_camera_checks_in_and_zone_camera_suggests_the_face`, `test_engine_flow.py::test_a_gate_camera_reports_no_violation_and_keeps_only_person_boxes` | Covered |
| BR-28 | 2 matches, 1 s apart, similarity 0.45 or more, face at least 36 px | BR-IDG-001, BR-IDG-009, BR-IDG-010, ADR-116 | `people/faceid.py` `_worker`; `people/identity.py` `match` | `test_srs_desktop.py::test_ppe_and_attendance_defaults_match_the_srs`, `test_faceid_debug.py::test_low_score_shows_closest_worker_and_score`, `test_faceid_debug.py::test_turned_face_is_still_matched_and_can_confirm`, `test_faceid_debug.py::test_turned_face_that_fails_does_not_count_as_unknown`, `test_faceid_debug.py::test_frontal_face_that_fails_does_count_as_unknown`, `test_gallery_names.py::test_several_angles_of_one_worker_match_by_the_closest_one` | Partial: the vote itself is not tested |
| BR-29 | First scan IN, next OUT; ignored within 5 minutes; no OUT before the shift end without a request | BR-IDG-012, ADR-124 | `gate/scanner.py` `decide`, `_not_yet` | `test_scanner.py::test_first_scan_checks_in_without_a_vest_number`, `test_scanner.py::test_rescan_message_says_when_to_scan_again`, `test_scanner.py::test_standing_at_the_kiosk_does_not_toggle`, `test_scanner.py::test_rescan_too_soon_is_ignored_then_later_checks_out`, `test_scanner.py::test_after_checkout_next_scan_checks_in_again`, `test_scanner.py::test_default_rescan_window_is_5_minutes`, `test_scanner.py::test_a_shorter_rescan_window_can_be_set`, `test_scanner.py::test_a_too_soon_rescan_tells_the_gate_screen_what_was_recorded_and_when_to_scan_again`, `test_scanner.py::test_rescans_before_the_shift_ends_are_ignored_then_it_checks_out` | Partial (G-03) |
| BR-30 | A check-in attaches to a shift from 60 minutes before its start | ADR-111, INT-5 | `erp/sync.py` `SQL_INSERT_CHECK_IN`; `gate/scanner.py` `_window_shift` | `test_scanner.py::test_in_the_check_in_window_it_is_chấm_công_vào_with_the_shift`, `test_scanner.py::test_outside_the_window_it_is_a_plain_in`, `test_srs_desktop.py::test_ppe_and_attendance_defaults_match_the_srs`; integration check 1 and 2 | Covered |
| BR-35 | A visit left open is closed 4 hours after the shift (the rule is in the database; the app calls it) | INT-11, FR-6.4 | `erp/sync.py` `_timers`, `_gate_in` | `test_sync.py::test_gate_in_closes_old_visit_then_checks_in`; integration check 12 | Covered |
| BR-77 | An open or approved leave early request lets the scanner check the person out | ADR-124 | `gate/scanner.py` `_time_off`; `erp/sync.py` `_time_off_rows`, `refresh_time_off_now` | `test_scanner.py::test_with_a_time_off_request_it_checks_out_before_the_shift_ends`, `test_scanner.py::test_without_a_time_off_request_it_still_waits_and_asks_the_erp_again`, `test_scanner.py::test_an_ordinary_check_out_after_the_shift_is_not_early`, `test_sync.py::test_time_off_requests_are_loaded_for_the_scanner`, `test_sync.py::test_an_erp_without_the_time_off_function_stops_asking`, `test_sync.py::test_a_blocked_early_check_out_makes_the_next_refresh_immediate` | Partial (G-03) |
| BR-78 | Each shift of the day has its own visit | ADR-111, FR-6.3 | `gate/scanner.py` `decide` | `test_scanner.py::test_a_new_shift_window_checks_in_again_even_without_a_check_out`; integration check 8 | Covered |

### 3.2 PPE monitoring and violations

| SRS | Requirement | Design | Code | Tests | Status |
|---|---|---|---|---|---|
| BR-40 | PPE is checked at any time, on every PPE camera | BR-IDG-007 | `engine.py` `_process` (no time-of-day condition) | `test_engine_flow.py::test_gate_camera_checks_in_and_zone_camera_suggests_the_face` | Covered |
| BR-41 | A hard hat counts only in the top 35% of the person; people under 40 px are ignored | BR-SAF-004, FR-4.3, FR-6.9 | `safety/rules.py` `associate_ppe`; `safety/monitor.py` `process` | `test_gate.py::test_helmet_in_hand_does_not_count_as_worn`, `test_safety.py::test_far_away_person_is_never_painted`, `test_srs_desktop.py::test_ppe_and_attendance_defaults_match_the_srs` | Covered |
| BR-42 | One reminder after 1.5 s, nothing saved; spoken only at CAM-02 | BR-SAF-002, FR-4.1a | `safety/monitor.py` `_remind` | `test_safety.py::test_reminder_comes_fast_and_only_once_then_violation_at_10s`, `test_safety.py::test_putting_the_hat_on_after_the_reminder_means_no_violation`, `test_safety.py::test_taking_it_off_again_gets_a_new_reminder`, `test_safety.py::test_missing_both_gets_the_combined_reminder`, `test_safety.py::test_reminder_can_be_switched_off` | Deviates (G-04) |
| BR-43 | Violation after 10 s without a hard hat or 3 s without a vest; seeing the item resets the timer | BR-SAF-001, BR-SAF-002, ADR-107 | `safety/monitor.py` `process` | `test_safety.py::test_reminder_comes_fast_and_only_once_then_violation_at_10s`, `test_safety.py::test_vest_violation_after_three_seconds`, `test_safety.py::test_seeing_the_item_once_resets_the_timer` | Covered |
| BR-44 | Same person, item and camera: at most once per 60 s | BR-SAF-003, ADR-107 | `safety/monitor.py` `CooldownBook` | `test_safety.py::test_same_person_same_item_waits_for_the_cooldown`, `test_safety.py::test_cooldown_is_per_camera` | Covered |
| BR-45 | Both items missing is one violation, `NO_HARD_HAT_AND_VEST` | BR-SAF-005, ADR-123 | `safety/monitor.py` `process`; `erp/mapping.py` `ERP_TYPES` | `test_safety.py::test_both_missing_is_two_violations` and `test_safety.py::test_both_timers_ending_together_still_give_two_violations_and_one_sentence` check the **opposite** of the SRS. `test_erp_mapping.py::test_types_map_to_erp_enum`, `test_erp_mapping.py::test_missing_both_becomes_one_row_with_a_stable_id` and integration check 3 pass, but on a type the live app no longer creates | Deviates (G-02) |
| BR-47 | In a zone, a face match of 0.45 or more is sent as a suggestion with its similarity | BR-SAF-006, FR-5.5, ADR-123 | `engine.py` `_process`; `web/state.py` `_to_erp`; `erp/mapping.py` `violation_rows` | `test_engine_flow.py::test_gate_camera_checks_in_and_zone_camera_suggests_the_face`, `test_engine_flow.py::test_ppe_camera_without_face_matching_reports_no_suggestion`, `test_safety.py::test_unknown_face_gives_no_suggestion`, `test_erp_mapping.py::test_no_suggestion_means_no_similarity`, `test_erp_mapping.py::test_similarity_is_clamped_to_zero_one` | Covered |
| BR-48 | The app never decides who violated | FR-5.6, ADR-123 | `erp/sync.py` `SQL_VIOLATION`, `_violation` | `test_sync.py::test_violation_sql_sends_a_suggestion_never_a_person`, `test_sync.py::test_an_old_queued_violation_with_a_person_sends_it_as_a_suggestion`; integration check 3, 4 and 6 | Covered |
| BR-55 | The alert says "Phát hiện thiếu {vật dụng} tại {khu vực}" with the time | FR-7.1, BR-SAF-006 | `safety/monitor.py` `speech_text`; `core/domain.py` `label_vi`; `web/state.py` `place_of` | `test_safety.py::test_violation_sentences_name_the_zone_not_the_person`, `test_safety.py::test_unrecognised_face_is_spoken_as_someone`, `test_camera_place.py::test_the_reference_names_the_zone_of_a_camera_code`, `test_camera_place.py::test_alerts_use_the_zone_once_the_erp_knows_it_and_the_camera_name_before` | Deviates (G-05): item and zone are given, the wording is different |

### 3.3 Desktop application

| SRS | Requirement | Design | Code | Tests | Status |
|---|---|---|---|---|---|
| BR-72 | Screens and speech in Vietnamese only | NFR-11 | `web/static/index.html`, `web/static/gate.html`, `web/static/app.js`; `gate/monitor.py` `checkin_speech`; `safety/tts.py` | `test_gate.py::test_checkin_speech_names_the_worker_and_what_is_missing`, `test_gate.py::test_check_out_speaks_goodbye_and_falls_back_to_the_code`, `test_scanner.py::test_kiosk_speaks_name_on_check_in_and_check_out` | Partial: only the spoken sentences are tested |
| BR-73 | Settings need a staff login: PBKDF2, 12 h session, 15 min lock after 5 failures | BR-WEB-002 to BR-WEB-005, ADR-114 | `web/auth.py` `AuthStore`; `web/app.py` `auth_guard`; `web/routes/account.py` `api_login` | `test_srs_desktop.py::test_five_failed_logins_lock_for_fifteen_minutes`, `test_srs_desktop.py::test_sessions_last_twelve_hours` (the login store works, but nothing enforces it) | Deviates (G-01) |
| BR-74 | Events are queued locally first, retried with waits up to 60 s, and never duplicated | BR-SYN-001 to BR-SYN-005, ADR-108, ADR-109 | `erp/outbox.py` `Outbox`; `erp/sync.py` `_drain_db`, `_db_loop`; `erp/mapping.py` `row_event_id` | `test_outbox.py::test_events_come_out_in_order`, `test_outbox.py::test_retry_keeps_the_head_until_its_time`, `test_outbox.py::test_failed_events_step_aside_and_can_be_requeued`, `test_outbox.py::test_event_id_is_kept`, `test_sync.py::test_violation_insert_and_retry_is_a_no_op`, `test_sync.py::test_drain_keeps_the_event_when_the_network_drops`, `test_sync.py::test_drain_marks_rejected_rows_failed_and_keeps_going` | Covered |
| BR-75 | Offline after 10 s without a frame; reconnect every 5 s | BR-VIS-005, FR-1.3, FR-1.7 | `vision/capture.py` `_reconnect` | `test_srs_desktop.py::test_ppe_and_attendance_defaults_match_the_srs` (the 5 s value only) | Partial (G-07) |
| BR-76 | Evidence kept 30 days; warning below 5 GB free | BR-REC-001, BR-REC-002, FR-8.5, FR-8.6 | `records/maintenance.py` `purge_old_evidence`, `check_disk` | `test_srs_desktop.py::test_ppe_and_attendance_defaults_match_the_srs` (the values only) | Partial (G-06) |

## 4. Functions, use cases and change requests

### 4.1 Desktop functions (SRS 3.2)

| SRS | Function | Use cases | Code | Tests | Status |
|---|---|---|---|---|---|
| 3.2.25 | Live Monitor | UC-08, UC-09, UC-23 | `web/routes/live.py` `stream`, `stream_still`, `ws`, `api_state`; `web/state.py` `snapshot`, `zone_summary`; `vision/render.py` `draw_frame`; `web/static/index.html` | `test_live_still.py::test_still_returns_latest_annotated_jpeg_and_is_not_cached`, `test_live_still.py::test_still_without_a_frame_yet_is_204`, `test_zone_summary.py::test_zone_summary_groups_live_counts_by_erp_zone`, `test_safety.py::test_video_paints_missing_vest_after_one_second_without_a_vest_box`, `test_engine_fps.py::test_draw_frame_downscales_first_and_scales_boxes`, `test_gate_board.py::test_the_dashboard_still_image_does_not_use_the_thread_pool` | Partial: the WebSocket feed and day counters are not tested |
| 3.2.26 | Gate Screen | UC-07, UC-14 | `gate/board.py` `GateBoard`, `attach_photos`; `web/routes/gate_board.py` `api_gate_board`; `web/static/gate.html`; `desktop.py` `gate_layout` | `test_gate_board.py::test_rows_numbered_with_names`, `test_gate_board.py::test_photos_matched_by_worker_direction_and_time`, `test_gate_board.py::test_cached_between_polls`, `test_gate_board.py::test_connection_error_reported_and_dropped`, `test_gate_board.py::test_while_supabase_hangs_other_requests_get_an_answer_at_once`, `test_desktop_layout.py::test_second_screen_gets_the_gate_window_full_screen`, `test_desktop_layout.py::test_one_screen_keeps_two_windows_side_by_side`, `test_desktop_layout.py::test_unknown_screens_fall_back_to_a_normal_window` | Covered |
| 3.2.27 | Gate Log | UC-23 | `web/routes/workers.py` `api_attendance_list`; `records/storage.py` `gate_for_day` | None | Untested |
| 3.2.28 | Violation History | UC-23 | `web/routes/violations.py` `api_violations`, `api_clear_violations`; `records/storage.py` `recent` | None | Untested |
| 3.2.29 | Desktop Login and Camera Settings | UC-22 | `web/routes/cameras.py` `api_cameras`, `api_cameras_config`, `api_scan`, `api_nvr_channels`; `web/routes/settings.py` `api_settings`; `vision/discovery.py` | `test_camera_add.py::test_new_rtsp_camera_is_added_and_saved`, `test_camera_add.py::test_duplicate_is_reported_and_nothing_is_saved`, `test_camera_add.py::test_missing_url_is_reported_as_invalid`, `test_camera_add.py::test_mixed_batch_adds_the_good_ones`, `test_camera_add.py::test_remove_reports_how_many_were_removed`, `test_camera_add.py::test_removing_a_missing_camera_saves_nothing`, `test_camera_place.py::test_a_camera_can_be_renamed_and_a_blank_name_keeps_the_old_one`, `test_hikvision.py::test_hikvision_path_main_and_sub`, `test_hikvision.py::test_discover_nvr_channels_keeps_only_live_channels`, `test_hikvision.py::test_discover_nvr_channels_unreachable` | Deviates (G-01) |
| 3.2.30 | Face Enrolment | UC-02 | `erp/sync.py` `process_enrolments`; `people/faceid.py` `embed_photo` | Integration check 11, which supplies the vector directly, so face matching is not exercised | Deviates (G-08) |
| 3.2.31 | Face Check-in Recording | UC-07, UC-18 | `gate/scanner.py` `ScannerMonitor`; `gate/monitor.py` `GateMonitor`, `_commit_in`, `_commit_out`; `erp/sync.py` `_gate_in`, `_gate_out` | `test_scanner.py::test_unrecognised_face_records_nothing`, `test_scanner.py::test_track_lost_while_waiting_for_ppe_still_checks_in`, `test_engine_flow.py::test_the_gate_checks_in_without_waiting_for_a_helmet_or_vest`, `test_sync.py::test_gate_out_checks_out`, `test_sync.py::test_gate_out_uploads_the_checkout_photo_to_a_fixed_path`, `test_sync.py::test_gate_out_without_an_open_visit_uploads_nothing`, `test_sync.py::test_rejected_checkout_photo_still_checks_out`, plus BR-27 to BR-30 above; gate-line role in [4.3](#43-gate-line-camera-role-cổng) | Partial (G-03) |
| 3.2.32 | PPE Detection and Violation Recording | UC-08, UC-09 | `vision/detector.py` `predict_batch`; `vision/tracker.py` `SimpleTracker`; `safety/rules.py`; `safety/monitor.py` `SafetyMonitor`; `records/storage.py` `save_evidence` | See BR-40 to BR-48 | Deviates (G-02, G-04, G-05) |
| 3.2.33 | Event Queue and Sync | UC-07, UC-09 | `erp/outbox.py` `Outbox`, `SyncGate`; `erp/sync.py` `ErpSync`; `web/routes/erp.py` `api_erp_retry`, `api_erp_clear` | BR-74 tests, plus `test_outbox.py::test_sync_gate_drops_events_while_sync_is_off`, `test_sync.py::test_unknown_camera_is_a_permanent_error`, `test_sync.py::test_upload_creates_the_snapshot_bucket_once`, `test_sync.py::test_evidence_bucket_matches_the_erp`, `test_sync.py::test_reference_refresh_loads_cameras_and_gallery_only`, `test_sync.py::test_gallery_refresh_is_not_starved_by_a_failing_queue`, `test_erp_queue_cleanup.py::test_clear_failed_removes_only_rejected_events`, `test_erp_queue_cleanup.py::test_clear_pending_violations_keeps_attendance`, `test_erp_queue_cleanup.py::test_camera_without_erp_code_is_not_sent`, `test_erp_queue_cleanup.py::test_code_unknown_to_erp_is_not_sent_once_the_list_is_loaded`, `test_erp_queue_cleanup.py::test_known_code_is_sent_and_offline_still_queues`, `test_erp_mapping.py::test_violation_row_contents`, `test_erp_mapping.py::test_confidence_is_percent_and_clamped`, `test_erp_mapping.py::test_box_is_percent_of_frame_and_clamped` | Covered |
| 3.2.40 | Evidence Cleanup and Disk Check | None in the SRS | `records/maintenance.py` `Maintenance` | None | Partial (G-06) |

### 4.2 Change requests (SRS 5.5)

| CR | Requirement | SRS says | Evidence in this repo | Status |
|---|---|---|---|---|
| CR-01 | Remove vest numbers | Done | `test_srs_desktop.py::test_vest_numbers_burst_alerts_and_telegram_are_gone`, `test_sync.py::test_an_old_queued_vest_fix_is_dropped_without_touching_the_erp`. The unused vest code was deleted on 2026-12-13 | Covered |
| CR-02 | Remove the burst alert | Done | `test_outbox.py::test_burst_alert_and_telegram_lanes_are_gone`, `test_sync.py::test_start_discards_burst_alerts_and_telegram_messages_of_the_old_app` | Covered |
| CR-04 | CAM-02 checks both directions at any time; zones outside shift hours too | Done | See BR-40 | Covered |
| CR-05 | Pending review with suggested person and similarity | Done | See BR-47 and BR-48 | Covered |
| CR-06 | One violation when both items are missing | Done | See BR-45 | Deviates (G-02) |
| CR-17 | Attach at most 60 minutes before the shift | Done | See BR-30 | Covered |
| CR-20 | Leave early lets the scanner check the person out | Done (web app) | See BR-77 | Partial (G-03) |
| CR-22 | Clock always on the gate screen | Done | `web/static/gate.html` `clock-time`; no automated test | Untested |
| CR-24 | Spoken reminders only at CAM-02 | Done | See BR-42 | Deviates (G-04) |

### 4.3 Gate-line camera role (Cổng)

The SRS allows this second attendance role in 3.2.29, but CAM-01 uses the face scanner. Design: ADR-105, BR-IDG-002 to BR-IDG-005, BR-IDG-008, FR-6.1 to FR-6.7.

| Behaviour | Code | Tests |
|---|---|---|
| A line decides IN or OUT, with a dead band | `gate/monitor.py` `GateLine` | `test_gate.py::test_line_sides_and_dead_band`, `test_gate.py::test_jitter_on_the_line_is_ignored`, `test_gate.py::test_stepping_back_over_the_line_cancels` |
| A recognised face is needed both ways | `gate/monitor.py` `_try_commit` | `test_gate.py::test_entering_with_a_face_checks_in_at_once`, `test_gate.py::test_entering_without_a_face_records_nothing`, `test_gate.py::test_leaving_by_face_checks_out`, `test_gate.py::test_leaving_without_a_face_records_nothing` |
| A repeated crossing within 30 s is ignored, across cameras on one door | `gate/monitor.py` `RepeatBook` | `test_gate.py::test_repeat_crossing_in_the_same_direction_is_suppressed`, `test_gate.py::test_two_gate_cameras_on_one_door_check_in_once`, `test_gate.py::test_separate_books_do_not_share` |
| The monitor can wait for PPE, then checks in anyway with a note. `Engine.start` switches this off (`check_ppe = False`), so the live app doesn't use it | `gate/monitor.py` `_needs_ppe`, `_commit_in` | `test_gate.py::test_ppe_wait_is_on_by_default`, `test_gate.py::test_require_ppe_off_checks_in_at_once_without_a_ppe_note`, `test_gate.py::test_require_ppe_waits_until_the_hat_goes_on_and_keeps_the_crossing_time`, `test_gate.py::test_require_ppe_times_out_and_still_checks_in_with_a_note`, `test_gate.py::test_full_ppe_check_in_speaks_the_name_only`, `test_gate.py::test_check_in_without_a_helmet_speaks_the_name_and_the_reminder`, `test_sync.py::test_gate_payload_carries_the_missing_ppe` |
| Gate cameras don't raise PPE alerts | `safety/monitor.py` `SafetyMonitor`; `engine.py` `_process` | `test_safety.py::test_gate_camera_is_quiet_and_tells_the_browser_not_to_speak` |

## 5. Non-functional requirements

Only those that concern the desktop app.

| SRS | Requirement | Code or evidence | Tests | Status |
|---|---|---|---|---|
| UI-04 | Desktop window with four Vietnamese tabs | `desktop.py` `main`; `web/static/index.html` | None | Untested |
| UI-05 | Full-screen gate page | `desktop.py` `gate_layout`; `web/static/gate.html` | `test_desktop_layout.py::test_second_screen_gets_the_gate_window_full_screen` | Partial: text size not checked |
| UI-06 | One spoken sentence at a time | `safety/tts.py` `Speaker` (one queue, one thread) | None (loudness is a site check) | Untested |
| SW-01 | Own database role with only the rights it needs | `core/config.py` `erp_db_params`; ADR-110 | `test_gate_board.py::test_erp_owner_login_is_never_used`, `test_gate_board.py::test_detection_login_from_env_becomes_psycopg_params`, `test_gate_board.py::test_steelsight_db_url_wins`, `test_gate_board.py::test_not_configured`, `test_gate_board.py::test_erp_sync_uses_the_detection_login_from_env`; integration check 6 and 13 | Covered |
| SW-05 | YOLO26 on TensorRT with fallback; InsightFace on CUDA or CPU | `vision/detector.py` `Detector`; `people/faceid.py` `_ort_providers` | `test_faceid_providers.py::test_cuda_choice_preloads_torch_first`, `test_faceid_providers.py::test_cpu_only_does_not_load_torch`, `test_faceid_providers.py::test_preload_survives_missing_torch` | Partial: the detector fallback is not tested |
| CI-01 | RTSP over TCP; camera passwords only on the site computer | `vision/capture.py` `_open`; `core/debug_console.py` | `test_debug_console.py::test_rtsp_password_is_masked` (console only) | Partial (G-09) |
| CI-02 | Rows over TLS, each with its event ID | `erp/sync.py` `_connect`; `core/config.py` `erp_db_params` | `test_outbox.py::test_event_id_is_kept`, `test_gate_board.py::test_connections_notice_a_dead_link` | Covered |
| CI-07 | Local pages only on the loopback address | `desktop.py` `_free_loopback_port` (a free port, not the fixed 8765 in the SRS); `web/access.py` `is_valid` | `test_launch_token.py::test_launch_url_carries_a_token_that_validates`, `test_launch_token.py::test_missing_or_wrong_tokens_are_refused`, `test_launch_token.py::test_launch_url_can_open_another_page`, `test_launch_token.py::test_next_page_stays_inside_the_app` | Partial: the address itself is not tested |
| PE-01 to PE-03 | Gate name in 3 s, reminder in 2.5 s, alert in 2 s | `vision/capture.py` `read_latest_pair`; `web/state.py` `_prewarm_gate_speech` | `test_frame_age.py::test_the_encoder_measures_how_old_the_frame_is`, `test_engine_fps.py::test_stream_encoder_keeps_only_latest_job` support this but don't measure it | Manual |
| PE-05 | 14 to 18 FPS per camera with 4 cameras | `engine.py` `_loop`; `scripts/bench_cameras.py`, `scripts/profile_engine.py` | `test_engine_fps.py::test_shrink_keeps_aspect_and_reports_scale`, `test_engine_fps.py::test_face_gets_full_res_frame_and_scaled_boxes` support this but don't measure it | Manual |
| RE-01 | Keeps working without the Internet | `erp/outbox.py`; `people/identity.py` `GalleryCache` | `test_gallery_cache.py::test_offline_start_matches_like_online`, `test_gallery_cache.py::test_vectors_from_another_model_are_not_loaded`, `test_erp_queue_cleanup.py::test_known_code_is_sent_and_offline_still_queues` | Partial: the 72-hour run is a manual test |
| RE-02 | No event lost or duplicated | See BR-74 | See BR-74 | Partial: the 15-minute limit and an app restart are not tested |
| RE-03 | Camera failure recovers without a restart | `vision/capture.py` `_run`, `stop` | `test_capture_stop.py::test_stopping_a_stuck_webcam_returns_and_the_camera_is_released_later`, `test_capture_stop.py::test_stopping_a_healthy_source_still_releases_it` | Partial (G-07) |
| RE-04 | Starts by itself after a power cut | None found | None | Missing (G-11) |
| AC-01 to AC-05 | Recognition and detection accuracy | `finetune/compare_live.py` compares models | None; no result recorded | Manual |
| SE-01 | Desktop passwords as PBKDF2 hashes | `web/auth.py` `_hash` | `test_srs_desktop.py::test_five_failed_logins_lock_for_fifteen_minutes` (a correct password is stored and checked) | Partial: the stored format is not checked |
| SE-05 | No secret in the repo; encrypted settings file | `core/config.py` `load_secrets`; `.gitignore` | None | Deviates (G-09) |
| PR-02 | Face vectors of deleted accounts erased | See BR-07 | See BR-07 | Covered |
| PR-03 | Local photos deleted after 30 days | See BR-76 | See BR-76 | Partial (G-06) |
| PR-04 | No video recorded, only photos | `records/storage.py` `save_evidence`; `gate/monitor.py` `_save` | None | Untested |
| MA-02 | Detection times are settings, not code | `core/config.py` `_OVERRIDABLE`; `web/routes/settings.py` `api_settings` | None for saving or loading settings | Untested |
| MA-03 | UTC in storage, Vietnam time on screen | `erp/mapping.py` `aware` | `test_erp_mapping.py::test_aware_adds_zone_only_to_naive_times` | Covered |
| MA-04 | Logs with time, level and event ID, kept 30 days | `core/debug_console.py` (console only) | `test_debug_console.py::test_describe_names_file_function_and_job`, `test_debug_console.py::test_requests_show_actions_and_errors_only` | Missing (G-10) |
| MA-05 | Tests run on every push | No CI configuration in this repo | None | Missing (G-10) |
| PO-02 | One installer, under 30 minutes, no Docker | `setup.bat`, `setup.ps1`, `build_exe.ps1`, `steelsight.spec` | None | Manual |

## 6. Design and module traceability

| Module | Code | Business rules | Decisions | TDS | Test spec | Automated tests |
|---|---|---|---|---|---|---|
| DPL Platform | `core/config.py`, `core/db.py`, `core/domain.py`, `core/debug_console.py`, `desktop.py`, `run.py` | BR-DPL-001 to 005 | ADR-101, 102, 113 | [TDS](03_implement/STEELSIGHT-DET-DPL-IMP-001_TDS.md) | [Spec](04_testing/STEELSIGHT-DET-DPL-TDD-001_Test-Spec.md) | `test_debug_console.py`, `test_desktop_layout.py` |
| VIS Vision and engine | `engine.py`, `vision/capture.py`, `vision/detector.py`, `vision/discovery.py`, `vision/optimizer.py`, `vision/render.py`, `vision/tracker.py` | BR-VIS-001 to 005 | ADR-103, 104, 121 | [TDS](03_implement/STEELSIGHT-DET-VIS-IMP-001_TDS.md) | [Spec](04_testing/STEELSIGHT-DET-VIS-TDD-001_Test-Spec.md) | `test_engine_flow.py`, `test_engine_fps.py`, `test_capture_stop.py`, `test_frame_age.py`, `test_hikvision.py` |
| SAF Safety rules | `safety/rules.py`, `safety/monitor.py`, `safety/tts.py`, `safety/alarm.py` | BR-SAF-001 to 006 | ADR-107, 123 | [TDS](03_implement/STEELSIGHT-DET-SAF-IMP-001_TDS.md) | [Spec](04_testing/STEELSIGHT-DET-SAF-TDD-001_Test-Spec.md) | `test_safety.py` |
| IDG Identity and gate | `people/faceid.py`, `people/identity.py`, `gate/monitor.py`, `gate/scanner.py`, `gate/board.py` | BR-IDG-001 to 014 (006, 011, 013 retired) | ADR-105, 111, 116, 117, 123, 124 | [TDS](03_implement/STEELSIGHT-DET-IDG-IMP-001_TDS.md) | [Spec](04_testing/STEELSIGHT-DET-IDG-TDD-001_Test-Spec.md) | `test_gate.py`, `test_scanner.py`, `test_gate_board.py`, `test_faceid_debug.py`, `test_faceid_providers.py`, `test_gallery_cache.py`, `test_gallery_names.py` |
| SYN ERP sync | `erp/mapping.py`, `erp/outbox.py`, `erp/sync.py` | BR-SYN-001 to 012 (007, 008 retired) | ADR-108, 109, 110, 119 | [TDS](03_implement/STEELSIGHT-DET-SYN-IMP-001_TDS.md) | [Spec](04_testing/STEELSIGHT-DET-SYN-TDD-001_Test-Spec.md) | `test_sync.py`, `test_outbox.py`, `test_erp_mapping.py`, `test_erp_queue_cleanup.py` |
| REC Records | `records/storage.py`, `records/report.py`, `records/reporter.py`, `records/maintenance.py` | BR-REC-001 to 005 (004 retired) | None specific | [TDS](03_implement/STEELSIGHT-DET-REC-IMP-001_TDS.md) | [Spec](04_testing/STEELSIGHT-DET-REC-TDD-001_Test-Spec.md) | `test_report_day.py` |
| WEB Web and access | `web/app.py`, `web/access.py`, `web/auth.py`, `web/deps.py`, `web/state.py`, `web/windows.py`, `web/routes/` | BR-WEB-001 to 008 | ADR-112, 114, 115, 121 | [TDS](03_implement/STEELSIGHT-DET-WEB-IMP-001_TDS.md) | [Spec](04_testing/STEELSIGHT-DET-WEB-TDD-001_Test-Spec.md) | `test_camera_add.py`, `test_camera_place.py`, `test_launch_token.py`, `test_live_still.py`, `test_zone_summary.py`, `test_srs_desktop.py` |

### 6.1 Code with no SRS requirement

| Code | What it does | Local source | Tests |
|---|---|---|---|
| `records/report.py` | Daily Excel report, and email | FR-8.7, FR-8.8, BR-REC-005 | `test_report_day.py::test_parse_day_accepts_only_real_dates`, `test_report_day.py::test_crafted_day_cannot_delete_folders`, `test_report_day.py::test_valid_day_still_builds_a_report`, `test_report_day.py::test_person_column_shows_the_name_or_not_identified` |
| `records/reporter.py` | Sends violations to a central server; off by default | None found | None |
| `vision/optimizer.py`, `web/routes/settings.py` `api_export` | Exports the model to ONNX or TensorRT | FR-2.7 | None |
| `core/debug_console.py` | Debug console for `debug.bat` | None found | `test_debug_console.py::test_file_map_lists_every_area`, `test_debug_console.py::test_blocked_console_does_not_block_writer`, `test_debug_console.py::test_tts_prints_the_exact_sentence` |
| `finetune/prepare_data.py`, `finetune/train_vest.py` | Trains the PPE model (supports AC-03) | None found | None |

Three more tests guard display names when the database role can't read full names: `test_gallery_names.py::test_full_name_is_display_name_and_code_kept_separately`, `test_gallery_names.py::test_legacy_three_tuple_rows_still_accepted` and `test_sync.py::test_gallery_falls_back_to_employee_code_without_full_name_grant`. `test_gate_board.py::test_falls_back_to_employee_code_without_name_grant` does the same for the gate screen. They trace to FR-5.11.

## 7. Stale references in the test specs

These test cases in `04_testing/` name a test that no longer exists, although they are marked as passing.

| Test case | Missing test |
|---|---|
| IDG-TC-002 | `test_gate.py` `test_entering_with_face_and_vest_checks_in_and_links` |
| IDG-TC-003 | `test_gate.py` `test_entering_waits_for_the_vest_number_then_checks_in_without_it` |
| IDG-TC-005 | `test_gate.py` `test_leaving_by_vest_number_on_the_back_checks_out_and_unlinks` |
| IDG-TC-009 | `test_gate.py` `test_vest_handover_moves_the_link` |
| IDG-TC-026 | `test_vest_ocr.py` `test_no_vest_box_still_queues_upper_body_when_loose` |
| IDG-TC-027 | `test_vest_ocr.py` `test_strict_mode_needs_a_vest_box` |
| IDG-TC-028 | `test_vest_ocr.py` `test_vest_box_crop_is_still_preferred` |
| IDG-TC-029 | `test_vest_ocr.py` `test_known_face_is_cut_off_so_it_cannot_be_read_as_zero` |
| IDG-TC-030 | `test_vest_ocr.py` `test_zero_reads_are_ignored_and_the_real_number_wins` |
| IDG-TC-031 | `test_vest_ocr.py` `test_debug_mode_shows_every_candidate_and_keeps_only_recent_crops` |
| IDG-TC-032 | `test_vest_ocr.py` `test_camera_clock_band_is_greyed_out_before_ocr` |
| IDG-TC-033 | `test_vest_ocr.py` `test_number_needs_n_confident_reads_in_a_row` |
| IDG-TC-034 | `test_scanner.py` `test_default_rescan_window_is_15_seconds` |
| IDG-TC-035 | `test_vest_fix.py` `test_wrong_ocr_number_is_replaced_locally_and_sent_to_erp` |
| IDG-TC-036 | `test_vest_fix.py` `test_vest_the_erp_does_not_have_is_linked_here_and_cleared_in_the_erp` |
| IDG-TC-037 | `test_vest_fix.py` `test_empty_number_removes_the_vest` |
| IDG-TC-038 | `test_vest_fix.py` `test_offline_still_queues_with_the_typed_number` |
| IDG-TC-040 | `test_vest_ocr.py` `test_fluctuating_reads_never_confirm` |
| IDG-TC-041 | `test_vest_ocr.py` `test_low_confidence_reads_never_confirm` |
| IDG-TC-042 | `test_vest_ocr.py` `test_confirmed_number_changes_only_after_a_full_run_of_another` |
| IDG-TC-043 | `test_vest_marker.py` `test_reads_straight_turned_and_blurred` |
| IDG-TC-044 | `test_vest_marker.py` `test_no_marker_reads_nothing_and_never_guesses` |
| IDG-TC-045 | `test_vest_marker.py` `test_id_zero_and_ids_above_the_max_are_ignored` |
| IDG-TC-046 | `test_vest_marker.py` `test_marker_crop_is_the_whole_person_with_a_margin` |
| IDG-TC-047 | `test_vest_marker.py` `test_marker_mode_confirms_after_two_sightings_without_a_vest_box` |
| IDG-TC-048 | `test_vest_marker.py` `test_setting_switches_the_reader_at_runtime` |
| IDG-TC-049 | `test_vest_marker.py` `test_printed_page_reads_back_as_its_vest_number` |
| IDG-TC-050 | `test_vest_marker.py` `test_twenty_cm_does_not_fit_a4_but_fits_a3` |
| SAF-TC-001 | `test_safety.py` `test_reminder_comes_fast_and_only_once_then_named_violation_at_10s` |
| SAF-TC-006 | `test_safety.py` `test_violation_sentences_name_the_person` |
| SYN-TC-004 | `test_erp_mapping.py` `test_vest_key_matches_by_digits` |
| SYN-TC-006 | `test_erp_mapping.py` `test_missing_both_becomes_two_rows_with_stable_ids_and_one_photo` |
| SYN-TC-008 | `test_erp_mapping.py` `test_burst_counter_alerts_once_per_window` |
| SYN-TC-009 | `test_erp_mapping.py` `test_burst_counter_counts_both_rows` |
| SYN-TC-010 | `test_outbox.py` `test_events_come_out_in_order_per_lane` |
| SYN-TC-017 | `test_sync.py` `test_gate_in_closes_old_visit_moves_the_link_then_checks_in` |
| SYN-TC-018 | `test_sync.py` `test_gate_in_with_unknown_vest_checks_in_without_a_link` |
| SYN-TC-019 | `test_sync.py` `test_gate_out_checks_out_and_unlinks` |
| SYN-TC-022 | `test_sync.py` `test_reference_refresh_loads_gallery_and_links_only_when_outbox_is_empty` |
| SYN-TC-028 | `test_sync.py` `test_vest_fix_moves_the_link_and_points_the_open_visit_at_it` |
| SYN-TC-029 | `test_sync.py` `test_vest_fix_sent_twice_creates_nothing_new` |
| SYN-TC-030 | `test_sync.py` `test_vest_fix_to_no_vest_unlinks_and_clears_the_visit` |
| SYN-TC-031 | `test_sync.py` `test_vest_fix_to_a_vest_the_erp_does_not_have_is_rejected` |
| VIS-TC-001 | `test_engine_flow.py` `test_gate_camera_checks_in_and_zone_camera_reports_a_named_violation` |

## 8. SRS rules outside this repository

Enforced by the web app or the database. Their tests are in the ERP repo (`04_testing/SRS-TRACEABILITY.md`).

| SRS | Area |
|---|---|
| BR-01 to BR-06, BR-08, BR-10, BR-11 | Accounts, access and consent |
| BR-13 to BR-19 | Zalo and notifications |
| BR-20 to BR-26 | Teams and shifts |
| BR-31 to BR-34, BR-36 to BR-39 | Late, early, paid hours, overtime, manual attendance |
| BR-46, BR-49 to BR-54 | Gate suggestion, violation review and alert routing |
| BR-56 to BR-71 | Safety score, tickets, month lock and report |

## 9. Keeping this up to date

1. When a requirement, rule or test changes, update its row here in the same commit.
2. Re-run the tests with `.venv\Scripts\python.exe -m pytest -q tests`. Two tests fail if `data/settings.json` changes the SRS defaults (G-12).
3. Put the SRS code in the test name or a comment (for example `# BR-43`), so a search finds it.
