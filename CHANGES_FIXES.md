# Fixes in this build
1. asr.py: Whisper fallback crashed (`snap.cuda_usable` does not exist -> `cuda_compatible`).
2. app.py: Settings model dropped `asr_engine`, `deepgram_api_key`, `auto_translate_after_caption` (never saved).
3. app.py: removed wildcard CORS; added same-origin/host guard (API keys + delete were reachable from any website).
4. app.py: batch-delete / delete validate job id (path traversal could delete other folders); also removes the uploaded copy.
5. queue_manager.py: Resume after Pause started the same job twice (duplicate runs); stale queue entries are skipped.
6. queue_manager.py: jobs stuck "processing" after closing the app are recovered on start.
7. queue_manager.py: cancel no longer overwrites completed jobs; cancel is respected before final write.
8. queue_manager.py / state_store.py: checkpoints cleared on success and when source language changes; auto-chain no longer re-translates finished jobs; real error text shown.
9. state_store.py: SQLite connections are always closed (file-lock/leak on Windows).
10. exporter.py: chunk_duration_sec < 30 skipped audio; half-written chunk files are no longer reused; NVENC probe uses the same ffmpeg; PCM audio fallback to AAC; safe temp SRT path for burn-in.
11. translator.py: MyMemory quota warning text was inserted as a subtitle; API keys moved from URL to headers (leaked in error text); 'yue' source mapped.
12. config.py: atomic settings save.
13. app.js: escape filename/error (HTML injection); "Saved" only if the save really succeeded.
14. Build_Official_EXE.bat: rebuild no longer deletes data/, models/, outputs/, uploads/.
