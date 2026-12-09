---
paths:
  - 'app/modules/jobs/**'
---

# Job search

The module map: `modules.md`.

- **Vacancy status**: every write (API, buttons, the bot) goes through
  `modules/jobs/status/status.py:write_status` — one conditional update + a `history` event in one
  transaction (`store.update`); Telegram follows via `tg_sync` (table `job_sync`,
  `modules/jobs/tg/notifications/status.py`), never inside the write. Design: `docs/design/status-write.md`.
- **CVs**: `modules/jobs/select/cv.py` (skills, titles, salaries) and `letters.py` mirror the owner's
  CVs in `D:\Work\Career\CV\Upload` and the letters in `Job-Search/cover-letters.md` — a CV or letter
  edit there is an edit here.
