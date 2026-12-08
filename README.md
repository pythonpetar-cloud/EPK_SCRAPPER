# Public Procurement Document Downloader

A Python script that bulk-downloads **contract award decisions** and **tender documentation** from the Serbian Public Procurement Portal ([jnportal.ujn.gov.rs](https://jnportal.ujn.gov.rs)), based on a JSON list of records.

Console messages and output file names are in Serbian.

## Features

- Downloads the award decision and the documentation ZIP for each tender lot
- Detects the real file format from its content (PDF, DOCX, XLSX, PPTX, ZIP), not from an assumed extension
- Rejects HTML pages and unrecognized responses instead of saving them as documents
- Skips valid files that are already downloaded, so it is safe to run again
- Writes through temporary `.part` files to avoid leaving half-written documents
- Waits between requests to avoid overloading the portal
- Produces a CSV report of the results

## Requirements

- Python 3.9 or newer (recommended)
- [`requests`](https://pypi.org/project/requests/)
- [`python-dotenv`](https://pypi.org/project/python-dotenv/)
- A valid user token and session cookie for the portal

## Installation

```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install requests python-dotenv
```

## Configuration

### 1. Credentials

Create a `.env` file next to the script:

```env
TOKEN=your_user_token
COOKIE=your_session_cookie
```

Both values are required. To find them, log in to the portal, open your browser's developer tools (**Network** tab) and download a document manually. In the `get-documents` request, the token is the `userToken` query parameter and the cookie is in the `Cookie` request header.

> **Warning:** these values give access to your session. Never commit or share them.

Suggested `.gitignore`:

```gitignore
.env
.venv/
tenders/
```

### 2. Input data

Place `odluke_o_dodeli_ugovora.json` in the folder you run the script from. It must contain a list of objects:

```json
[
  {
    "TenderId": 100001,
    "TenderName": "Example tender",
    "LotId": 200001,
    "LotNo": 1,
    "LotTitle": "Example lot",
    "PublishDate": "2026-01-15T10:00:00"
  }
]
```

The values above are illustrative. Use `PublishDate` exactly as the portal provides it.

| Field | Used for | If missing |
|---|---|---|
| `TenderId` | Grouping, folder name, ZIP request | Record is skipped (console warning only) |
| `LotId` | Both downloads | Both downloads are skipped |
| `PublishDate` | Award decision request | Decision is skipped |
| `LotNo` | File names | `bez_broja` ("no number") is used |
| `TenderName` | Folder name | Falls back to `LotTitle`, then `Bez naziva` |

### 3. Settings

Constants at the top of the script:

| Constant | Default | Description |
|---|---|---|
| `JSON_FILE` | `odluke_o_dodeli_ugovora.json` | Input file |
| `OUTPUT_DIR` | `tenders` | Output folder |
| `DELAY` | `5` | Seconds to wait after each request |
| `TIMEOUT` | `90` | Request timeout in seconds |
| `TENDERS_WITHOUT_ZIP` | `{"165046"}` | Tender IDs confirmed to have no documentation ZIP |

Add an ID to `TENDERS_WITHOUT_ZIP` only after checking on the portal that the documentation really does not exist.

## Usage

```bash
python download_tenders.py
```

Replace `download_tenders.py` with the name of your script file.

## Output

```text
tenders/
├── download_report.csv
└── <TenderId>_<TenderName>/
    ├── naziv_zapisa.txt
    ├── odluka_partija_<LotNo>_<LotId>_<PublishDate>.pdf
    └── dokumentacija_partija_<LotNo>_<LotId>.zip
```

- `odluka_...` is the award decision (PDF, DOCX, XLSX or PPTX)
- `dokumentacija_...` is the tender documentation archive
- `naziv_zapisa.txt` holds the full tender name

## Report

`download_report.csv` has the columns `TenderId`, `LotId`, `Type` (`ODLUKA` or `ZIP`), `Status` and `Details`.

| Status | Meaning |
|---|---|
| `downloaded` | File was saved |
| `already_exists` | A valid file was already there |
| `not_available` | Server returned an empty response, or the tender is in `TENDERS_WITHOUT_ZIP` |
| `skipped` | A required field is missing |
| `error` | Request, format or file-writing problem |

## Troubleshooting

| Problem | What to do |
|---|---|
| `TOKEN nije pronadjen` / `COOKIE nije pronadjen` | Check that `.env` exists and contains both values |
| `JSON fajl nije pronadjen` | Run the script from the folder that contains the JSON file |
| Server returned HTML instead of a document | The session has probably expired: update `TOKEN` and `COOKIE`, then check the request parameters |
| ZIP request returned another format | Check that tender and lot manually on the portal |

## Known limitations

- The report is overwritten on each run and is written only at the end, so an interrupted run does not save it.
- Failed downloads are not retried automatically. Run the script again to retry them.
- A `LotNo` containing a dot (such as `1.2`) truncates the file name, which can make different lots collide.
- A repeated `TenderId` and `LotId` pair gets no second ZIP report entry.

## Disclaimer

This is an unofficial tool, not affiliated with the Public Procurement Office. Follow the portal's terms of use.
