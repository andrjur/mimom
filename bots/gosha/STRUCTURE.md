# Gosha source map / Карта исходников

98 Python files. Runtime data and private credentials are excluded.

| File | Purpose | Classes and functions |
|---|---|---|
| apply_bot_update.py | Apply an idle bot update with captured preflight output and exact PID checks. | find_bot_processes, apply |
| audit_task_context.py | Read-only numerical audit. Never export raw prompts, instructions or secrets. | inspect, main |
| backfill_usage_stats.py | One-time numerical recovery from bot-specific Codex sessions, never raw copies. | import_helpers, scan_session, main |
| bot_lifecycle.py | Check the exact Python environment and preserve startup diagnostics. | preflight, launch |
| bot_log_report.py | Local, dependency-free Telegram activity report. Never reads bot credentials. | safe, topic, record, read_events, build, start_reporter |
| browser_sources.py | Source-specific browser recovery instructions for the tool-enabled engine. | context |
| calendar_bot.py | Dispatch personal calendar operations before entering any model engine. | handle |
| calendar_google.py | Personal OAuth grants and Google Calendar writes, without any model executor. | protect, GoogleCalendar, check_configuration, start_callback |
| calendar_intents.py | Calendar requests that require no language-model call. | matches, timezone, parse, event_id, utcstamp, google_link, ics |
| calendar_offer_delivery.py | Queue the owner's authorized calendar offer once per current bot user. | main |
| calendar_relay.py | Outbound-only OAuth relay. Google refresh tokens never go to the relay. | request, table, register, poll_once, start |
| calendar_service.py | A separate persistent worker: calendar commands do not wait for model jobs. | CalendarService |
| codex_usage_session.py | Read task-scoped counter differences, never attribute thread totals to a task. | locate, events, counter, prepare, extract, measured, observable_actions |
| compact_io.py | Small, factual per-stage token reports shared by both bots. | amount, inventory_line, lines |
| context_budget.py | Bound API text context without modifying the conversation archive. | sent_time, digest, ContextTooLarge, size, clip, text_content, terms, excerpt, build, request_metadata |
| context_history.py | Owner-scoped Telegram history packets; raw jobs and Codex sessions remain intact. | reference, history, packet, remember_thread, resume_for_job, select_thread, accept_thread, handoff_note, remember_message |
| context_scopes.py | Named priorities inside one user's persistent conversation. Never erase a thread. | setup, command, prompt_context |
| crm_backup.py | Private local CRM snapshots with pagination. No bot tokens in the backup. | backup |
| crm_bot.py | Limited CRM command client. Credentials never enter model prompts. | matches, parse, NoRedirect, handle, request |
| crm_service.py | Persistent CRM queue, independent of model execution and quotas. | CrmService |
| demo_assistant.py | Bounded public text demo with isolated storage, quotas and no agent tools. | clipped, packet, Demo, service, route |
| deploy_crm.py | Build and deploy CRM workflows using native data tables, no owner API key in workflows. | api, config, ensure_tables, Workflow, data_pipeline, control_workflow, worker_workflow, deploy |
| diagnose_gosha.py | Read-only native-account diagnostic. Never consumes Telegram updates. | diagnose |
| direct_commands.py | Local help and access management, never delegated to a language model. | command, handles, role, valid_invite, handle |
| execution_permissions.py | Set execution permissions explicitly for both fresh and resumed requests. | sandbox_for, command |
| export_task_trace.py | Owner-local evidence export. Preserve allowed JSONL records byte for byte. | sha, allowed, put, export, make_readme, verify, main |
| filler_cleaner.py | Local, conservative filler removal for Telegram media. | _command, probe, filler, transcript_words, normalized, context_at, silence_ranges, semantic_decisions, find_fillers, remaining, clean |
| gonka_agents.py | Two bounded text helpers for supplied transcripts, with no tools or history. | command, _config, _save, _audit, enrich |
| knyazev_fallback.py | Text-only Gonka fallback with account-bound context and no tool execution. | quota_error, engine, command, session_messages, ledger, recent, continuity, context_report, generate |
| long_audio.py | Bounded-memory ASR for long recordings, with complete timestamped output. | windows, transcribe |
| media_plan.py | Owner-only editorial plan. Public themes and private conversation inbox stay separate. | rows, daily_text, capture, collect_sessions, bounded_lines, export_inbox, export_public, install_schedule |
| media_transport.py | Cloud/local Telegram Bot API downloads with media-specific errors. | MediaTooLarge, api_root, size_error, download |
| message_batch.py | Prepare every item in a combined request, preserving order and attachments. | NeedsInput, input_warning, prepare |
| pdf_audio.py | Read PDF pages and send a visible JPEG plus audio for each page. | send_audio, send_picture, read_pdf |
| personal_corpus.py | Read-only, account-bound source material shared by that account's scopes. | words, prompt_context |
| piper_voice.py | Модуль локального бота. | synthesize |
| prepare_source.py | Local source intake: provided transcript, YouTube captions/cache, or local ASR. | main |
| primary_recovery.py | Read real Codex reset windows without a model turn; label provisional answers. | PrimaryDeferred, read_limits, reset_plan, plan, known_exhausted, reserve_label |
| proactive.py | Persistent personal reminders and owner-only incoming-message notifications. | Proactive |
| prompt_lessons.py | Account-bound prompt practice routed through the existing durable task queue. | compact_prompt, finish_text, next_run, configure, recent_tasks, build_prompt, dispatch |
| receipt_images.py | Personal receipt preferences and a manually reviewed image allowlist. | Receipts |
| reliable_delivery.py | Per-job delivery checkpoints. Telegram has no exactly-once send key. | RetryTask, atomic_json, Delivery |
| repair_telegram_polling.py | Restore the existing local polling bot from its native Windows account. | telegram, repair |
| restart_bot_when_idle.py | Apply a verified local bot update after the requesting task has been delivered. | status, normalized, verify, request_finished, main |
| runtime_paths.py | Resolve the desktop CLI even when launched by Windows Startup. | codex_executable |
| rusgpt_accounts.py | Per-Telegram-user keys, encrypted with Windows DPAPI before persistence. | _path, exists, personal_key, save_key, matches, command |
| skill_packages.py | Install new skill packages explicitly requested by the bot owner. | requested, install |
| sync_skill_library.py | Build a portable reference library without changing installed skills or user edits. | metadata, digest, sync |
| task_queue.py | Durable jobs with delayed retries and explicit publication recovery boundaries. | TaskQueue |
| telegram_bridge.py | Модуль локального бота. | save, profile, authorized, create_invite, redact, log_error, log_poll, api, telegram_html, message_chunks, send, upload, download, transcribe, synthesize, digest, offer_publication, deliver_result, reserve_result, run, notify_usage, enqueue, queue_worker, process_update |
| telegram_delivery_log.py | Outgoing API audit, without credentials or raw exception URLs. | record_delivery, audit_api |
| telegram_incoming_log.py | Audit incoming sender metadata before authorization, without message bodies. | audit_incoming |
| telegram_progress.py | Explicit, audited progress messages for the opted-in owner. No poller or restart. | send |
| telegram_rich.py | Native Telegram Rich Markdown, with ordered delivery for older APIs. | parts, deliver |
| test_apply_bot_update.py | Модуль локального бота. | Gone, Zombie, UpdateTests |
| test_bot_lifecycle.py | Модуль локального бота. | LifecycleTests |
| test_calendar.py | Модуль локального бота. | CalendarTests |
| test_calendar_relay.py | Модуль локального бота. | RelayTests |
| test_compact_io.py | Модуль локального бота. | CompactTests |
| test_context_audio.py | Модуль локального бота. | ScopeTests, TransportTests, AudioTests |
| test_context_budget.py | Модуль локального бота. | ContextBudgetTests |
| test_context_history.py | Модуль локального бота. | HistoryTests |
| test_crm.py | Модуль локального бота. | CrmTests |
| test_demo_assistant.py | Модуль локального бота. | DemoTests |
| test_direct_commands.py | Модуль локального бота. | CommandTests |
| test_execution_permissions.py | Модуль локального бота. | ExecutionPermissionsTests |
| test_export_task_trace.py | Модуль локального бота. | event, TraceTests |
| test_gonka_agents.py | Модуль локального бота. | Response, Session, HelpersTest |
| test_knyazev_fallback.py | Модуль локального бота. | FallbackTests |
| test_media_plan.py | Модуль локального бота. | MediaPlanTests |
| test_media_transport_retry.py | Модуль локального бота. | DownloadRetryTests |
| test_message_batch.py | Модуль локального бота. | item, BatchTests |
| test_primary_recovery.py | Модуль локального бота. | PrimaryRecoveryTests |
| test_proactive.py | Модуль локального бота. | ProactiveTests |
| test_prompt_lessons.py | Модуль локального бота. | PromptLessonTests |
| test_receipts_corpus.py | Модуль локального бота. | ReceiptTests, CorpusTests |
| test_reliable_delivery.py | Модуль локального бота. | RecoveryTests |
| test_repair_polling.py | Модуль локального бота. | RepairTests |
| test_rusgpt_accounts.py | Модуль локального бота. | cipher, PersonalKeyTests |
| test_skill_packages.py | Модуль локального бота. | PackageTests |
| test_task_queue.py | Модуль локального бота. | QueueTests |
| test_telegram_incoming.py | Модуль локального бота. | IncomingAuditTests |
| test_telegram_progress.py | Модуль локального бота. | ProgressTest |
| test_telegram_rich.py | Модуль локального бота. | RichTests |
| test_text_providers.py | Модуль локального бота. | ProviderTests |
| test_text_skill_library.py | Модуль локального бота. | LibraryTests |
| test_transcript_context.py | Модуль локального бота. | TranscriptTests |
| test_usage_stats.py | Модуль локального бота. | UsageTests |
| test_vk_sources.py | Модуль локального бота. | VKSourceTests |
| test_voice_preferences.py | Модуль локального бота. | VoicePreferencesTests |
| test_youtube_sources.py | Модуль локального бота. | YouTubeTests |
| text_providers.py | Explicit text-only providers. Secrets never appear in diagnostics or URLs. | env_key, model_options, model_for, requires_personal, refresh_prices, settings |
| text_skill_library.py | Select local skill instructions for a text-only provider; never execute helpers. | tokens, load, command, select, bundle, audit |
| transcript_context.py | Bound source text in model context; retain the complete original on disk. | excerpt, archive |
| usage_stats.py | Private numerical telemetry. Owner-only commands; no prompts, keys or raw logs. | db, identifier, normalize, begin, finish, record_call, safe_call, capture_codex, stamp, import_durations, totals, number, token_lines, action_summary, duration, queue_created, task_report, report, command, configure_owner_notifications, prepare_notification, pending_notifications, notification_inflight, notify_owner, safe_begin, safe_finish, recover_interrupted |
| vk_sources.py | Bounded public VK clip/video input: local speech, sampled frames, Knyazev text analysis. | video_ids, download, sample_frames, analyse, prepare |
| voice_preferences.py | Persistent reply voice preference; incoming speech recognition stays enabled. | observe, command, allowed |
| youtube_sources.py | Free transcript-first YouTube input, bounded local ASR fallback, per-user cache. | check_dependencies, video_ids, caption_text, api_transcript, ytdlp, fetch, prepare |
