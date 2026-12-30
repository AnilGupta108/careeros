# Attribution and notices

No source files, assets, prompts, or datasets from the candidate repositories have been copied into CareerOS. One package matching a downloaded candidate repository, `python-openxml/python-docx`, is installed as a runtime dependency (`python-docx` 1.2.0); it is imported by `src/careeros/export.py` and is not vendored. See the [repository usage ledger](../../repos.md).

Before any reuse:

- Record canonical repository URL, exact commit SHA, license, copyright notice, file paths, and modifications.
- Preserve source license headers and include required license/notice files.
- Record transitive dependency licenses and produce an SBOM for shipped software.
- Verify dataset and API terms separately from source-code licenses.
- Do not infer reuse rights from public availability, stars, or GitHub license badges.

## Focused capability references reviewed

| Repository | Evidence reviewed | License evidence | CareerOS disposition |
|---|---|---|---|
| [Shanidhya01/Resume-Builder](https://github.com/Shanidhya01/Resume-Builder) | Local ZIP snapshot: `README.md`, `LICENSE`, `lib/resumes.js`, `lib/ats/analysis.js`, `components/Editor/MultiEditor.js`, `store/slices/resumeSlice.js`. README features are project claims; source observations include structured sections, add/delete/reorder editor operations, Firestore CRUD/version snapshots, and composed ATS analysis. | MIT license text present. Snapshot commit SHA is not recorded. | Independently implemented a CareerOS editor built around verified candidate facts and CareerOS's versioned SQLite API. No source files, assets, prompts, or dependencies copied. Do not import its Firebase, public-sharing, or AI behavior without separate review. |
| [seb-krols/email_triage](https://github.com/seb-krols/email_triage) | Local ZIP snapshot: `README.md`, `LICENSE`, `backend/auth.py`, `backend/main.py`, `backend/gmail_client.py`, `backend/settings.py`, `frontend/app.js`, `requirements.txt`. Source inspection found Gmail OAuth and inbox triage/draft patterns; the reviewed auth persists OAuth credentials to `token.json` in plaintext. | MIT license text present. Snapshot commit SHA is not recorded. | Candidate for a Gmail dashboard, not yet integrated. Do not reuse plaintext token-file handling; a CareerOS integration must use OAuth and protected credential storage, explicit scopes, and user-confirmed external actions. No source code or dependencies copied. |

These are focused source reviews, not complete repository audits. No source code was copied from these two capability-reference repositories. The separate `python-docx` runtime dependency has an MIT notice to preserve when distributing the dependency bundle; see the dependency record below.

## Runtime dependency matching a candidate repository

| Repository | Package/version | License/copyright evidence | Usage |
|---|---|---|---|
| [python-openxml/python-docx](https://github.com/python-openxml/python-docx) | `python-docx` 1.2.0, installed from the package index; declared as `python-docx>=1.1` in `pyproject.toml` | Downloaded snapshot's MIT `LICENSE`: Copyright (c) 2013 Steve Canny. Root license scan also records MIT. Exact package-to-snapshot commit relationship is not established. | Imported `Document` and `Pt` APIs for DOCX generation in `src/careeros/export.py`; no upstream source files copied. Preserve the package's MIT notice in any distributed dependency bundle. |
