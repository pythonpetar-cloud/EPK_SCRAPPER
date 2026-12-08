import csv
import json
import os
import re
import time
import zipfile
from io import BytesIO
from pathlib import Path

import requests
from dotenv import load_dotenv


# ==================================================
# CONFIGURATION
# ==================================================

load_dotenv()

JSON_FILE = Path("odluke_o_dodeli_ugovora.json")
OUTPUT_DIR = Path("tenders")
DOCUMENTS_URL = "https://jnportal.ujn.gov.rs/get-documents"

DELAY = 5
TIMEOUT = 90

# .env se ne menja. Skripta samo cita postojece vrednosti.
TOKEN = os.getenv("TOKEN")
COOKIE = os.getenv("COOKIE")

# Tenderi za koje je provereno na portalu da ZIP dokumentacija ne postoji.
# Dodaj TenderId ovde samo kada proveris da dokumentacija zaista ne postoji.
TENDERS_WITHOUT_ZIP = {"165046"}


# ==================================================
# VALIDATE ENVIRONMENT
# ==================================================

if not TOKEN:
    raise RuntimeError(
        "TOKEN nije pronadjen. Proveri da li .env sadrzi TOKEN=..."
    )

if not COOKIE:
    raise RuntimeError(
        "COOKIE nije pronadjen. Proveri da li .env sadrzi COOKIE=..."
    )


# ==================================================
# HTTP SESSION
# ==================================================

session = requests.Session()
session.headers.update({
    "Cookie": COOKIE,
    "User-Agent": "Mozilla/5.0",
    "Accept": "*/*",
})


# ==================================================
# HELPERS
# ==================================================

def safe_filename(value, max_length=120):
    """Priprema naziv za koriscenje u imenu foldera/fajla."""
    value = str(value or "Bez naziva")
    value = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", value)
    value = re.sub(r"\s+", " ", value).strip()
    value = value.rstrip(". ")
    return value[:max_length].strip()


def safe_id(value):
    """Pretvara ID u string bez nepotrebnih razmaka."""
    if value is None:
        return ""
    return str(value).strip()


def detect_file_type(content):
    """
    Prepoznaje PDF, DOCX, XLSX, PPTX i obican ZIP.
    DOCX/XLSX/PPTX su tehnicki ZIP arhive, pa proveravamo njihov sadrzaj.
    """
    if not content:
        return None

    if content.startswith(b"%PDF"):
        return "pdf"

    if not content.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return None

    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            names = set(archive.namelist())

            if "word/document.xml" in names:
                return "docx"

            if "xl/workbook.xml" in names:
                return "xlsx"

            if "ppt/presentation.xml" in names:
                return "pptx"

            # Validan ZIP, ali nije prepoznat kao Office dokument.
            return "zip"

    except zipfile.BadZipFile:
        return None


def is_valid_file(path, expected_type):
    """Proverava postojeci fajl po stvarnom formatu, ne samo po ekstenziji."""
    if not path.exists() or path.stat().st_size == 0:
        return False

    try:
        detected_type = detect_file_type(path.read_bytes())
    except OSError:
        return False

    if expected_type == "decision":
        return detected_type in {"pdf", "docx", "xlsx", "pptx"}

    if expected_type == "zip":
        return detected_type == "zip"

    return detected_type == expected_type


def download_file(params, destination_stem, expected_type):
    """
    Preuzima dokument, prepoznaje stvarni format i tek onda ga cuva.
    destination_stem je putanja bez ekstenzije.

    Vraca: (success, saved_path, status_or_error)
    """
    temp_file = destination_stem.with_name(
        destination_stem.name + ".part"
    )

    response = None

    try:
        response = session.get(
            DOCUMENTS_URL,
            params=params,
            timeout=TIMEOUT,
        )
        response.raise_for_status()

        content = response.content

        if not content:
            return False, None, "not_available: server je vratio prazan odgovor"

        content_type = response.headers.get("Content-Type", "").lower()

        if "text/html" in content_type:
            return False, None, (
                "error: server je vratio HTML umesto dokumenta; "
                "proveri TOKEN, COOKIE i parametre zahteva"
            )

        detected_type = detect_file_type(content)

        if detected_type is None:
            return False, None, (
                "error: odgovor nije prepoznat kao validan PDF, Office dokument ili ZIP"
            )

        if expected_type == "zip" and detected_type != "zip":
            return False, None, (
                f"error: ZIP zahtev je vratio format '{detected_type}', a ne ZIP arhivu"
            )

        if expected_type == "decision" and detected_type not in {
            "pdf", "docx", "xlsx", "pptx"
        }:
            return False, None, (
                f"error: zahtev za odluku vratio je neocekivan format '{detected_type}'"
            )

        extension = {
            "pdf": ".pdf",
            "docx": ".docx",
            "xlsx": ".xlsx",
            "pptx": ".pptx",
            "zip": ".zip",
        }[detected_type]

        destination = destination_stem.with_suffix(extension)

        # Ako vec postoji validan fajl istog imena i formata, ne prepisujemo ga.
        if is_valid_file(destination, expected_type):
            return True, destination, "already_exists"

        temp_file = destination.with_name(destination.name + ".part")
        temp_file.write_bytes(content)
        temp_file.replace(destination)

        return True, destination, detected_type

    except requests.RequestException as error:
        return False, None, f"error: HTTP/request problem: {error}"

    except OSError as error:
        return False, None, f"error: problem pri upisu fajla: {error}"

    finally:
        if temp_file.exists():
            try:
                temp_file.unlink()
            except OSError:
                pass


def add_result(results, tender_id, lot_id, file_type, status, details=""):
    results.append({
        "TenderId": tender_id,
        "LotId": lot_id,
        "Type": file_type,
        "Status": status,
        "Details": details,
    })


def save_report(results):
    """Cuva CSV evidenciju preuzetih, nedostupnih i neuspesnih dokumenata."""
    report_file = OUTPUT_DIR / "download_report.csv"

    with report_file.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=[
                "TenderId",
                "LotId",
                "Type",
                "Status",
                "Details",
            ],
        )
        writer.writeheader()
        writer.writerows(results)


# ==================================================
# LOAD JSON
# ==================================================

if not JSON_FILE.exists():
    raise FileNotFoundError(
        f"JSON fajl nije pronadjen: {JSON_FILE.resolve()}"
    )

with JSON_FILE.open("r", encoding="utf-8") as file:
    records = json.load(file)

if not isinstance(records, list):
    raise ValueError("JSON mora sadrzati listu zapisa.")

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

print("=" * 65)
print("JAVNE NABAVKE - DOWNLOAD MANAGER")
print("=" * 65)
print(f"Ukupno redova u JSON-u: {len(records)}")


# ==================================================
# GROUP RECORDS BY TENDER
# ==================================================

tenders = {}

for record in records:
    tender_id = safe_id(record.get("TenderId"))

    if not tender_id:
        print("Upozorenje: zapis bez TenderId - preskacem.")
        continue

    tenders.setdefault(tender_id, []).append(record)

print(f"Jedinstvenih tendera: {len(tenders)}")


# ==================================================
# COUNTERS AND REPORT
# ==================================================

results = []

decision_downloaded = 0
decision_existing = 0
decision_skipped = 0
decision_unavailable = 0
decision_errors = 0

zip_downloaded = 0
zip_existing = 0
zip_skipped = 0
zip_unavailable = 0
zip_errors = 0


# ==================================================
# MAIN DOWNLOAD LOOP
# ==================================================

for tender_index, (tender_id, tender_records) in enumerate(
    tenders.items(),
    start=1,
):
    first_record = tender_records[0]

    tender_name = (
        first_record.get("TenderName")
        or first_record.get("LotTitle")
        or "Bez naziva"
    )

    folder_name = f"{tender_id}_{safe_filename(tender_name)}"
    tender_dir = OUTPUT_DIR / folder_name
    tender_dir.mkdir(parents=True, exist_ok=True)

    # Cuvamo naziv tendera.
    (tender_dir / "naziv_zapisa.txt").write_text(
        str(tender_name),
        encoding="utf-8",
    )

    print("\n" + "=" * 65)
    print(
        f"TENDER [{tender_index}/{len(tenders)}] "
        f"ID: {tender_id}"
    )
    print(tender_name)
    print("=" * 65)

    processed_zip_keys = set()

    for record_index, record in enumerate(tender_records, start=1):
        lot_id = safe_id(record.get("LotId"))
        lot_no = record.get("LotNo")
        publish_date = record.get("PublishDate")

        lot_label = (
            safe_filename(lot_no, max_length=40)
            if lot_no not in (None, "")
            else "bez_broja"
        )

        print(f"\n  Zapis {record_index}/{len(tender_records)}")
        print(f"  LotId: {lot_id or 'nedostaje'}")
        print(f"  Partija: {lot_label}")

        # --------------------------------------------------
        # ODLUKA O DODELI UGOVORA
        # Endpoint moze vratiti PDF ili DOCX.
        # --------------------------------------------------

        if not lot_id or not publish_date:
            decision_skipped += 1
            print("  Odluka preskocena: nedostaje LotId ili PublishDate.")

            add_result(
                results, tender_id, lot_id, "ODLUKA",
                "skipped", "Nedostaje LotId ili PublishDate",
            )

        else:
            date_tag = re.sub(
                r"[^0-9A-Za-z_-]",
                "-",
                str(publish_date),
            )

            decision_stem = tender_dir / (
                f"odluka_partija_{lot_label}_{lot_id}_{date_tag}"
            )

            existing_decision = next(
                (
                    candidate
                    for candidate in (
                        decision_stem.with_suffix(".pdf"),
                        decision_stem.with_suffix(".docx"),
                        decision_stem.with_suffix(".xlsx"),
                        decision_stem.with_suffix(".pptx"),
                    )
                    if is_valid_file(candidate, "decision")
                ),
                None,
            )

            if existing_decision:
                decision_existing += 1
                print(
                    "  Odluka vec postoji: "
                    f"{existing_decision.name}"
                )
                add_result(
                    results, tender_id, lot_id, "ODLUKA",
                    "already_exists", existing_decision.name,
                )

            else:
                decision_params = {
                    "entityId": lot_id,
                    "objectMetaId": 2,
                    "documentGroupId": 169,
                    "associationTypeId": 1,
                    "userToken": TOKEN,
                    "timestamp": publish_date,
                }

                success, saved_path, result = download_file(
                    decision_params,
                    decision_stem,
                    "decision",
                )

                if success:
                    if result == "already_exists":
                        decision_existing += 1
                        print(f"  Odluka vec postoji: {saved_path.name}")
                        add_result(
                            results, tender_id, lot_id, "ODLUKA",
                            "already_exists", saved_path.name,
                        )
                    else:
                        decision_downloaded += 1
                        print(
                            f"  Odluka preuzeta ({result.upper()}): "
                            f"{saved_path.name}"
                        )
                        add_result(
                            results, tender_id, lot_id, "ODLUKA",
                            "downloaded", f"{saved_path.name}; format={result}",
                        )
                elif result.startswith("not_available:"):
                    decision_unavailable += 1
                    print(f"  Odluka nije dostupna: {result}")
                    add_result(
                        results, tender_id, lot_id, "ODLUKA",
                        "not_available", result,
                    )
                else:
                    decision_errors += 1
                    print(f"  ODLUKA GRESKA: {result}")
                    add_result(
                        results, tender_id, lot_id, "ODLUKA",
                        "error", result,
                    )

                time.sleep(DELAY)

        # --------------------------------------------------
        # ZIP DOKUMENTACIJA
        # --------------------------------------------------

        if not lot_id:
            zip_skipped += 1
            print("  ZIP preskocen: nedostaje LotId.")
            add_result(
                results, tender_id, lot_id, "ZIP",
                "skipped", "Nedostaje LotId",
            )
            continue

        zip_key = (tender_id, lot_id)

        if zip_key in processed_zip_keys:
            print("  ZIP preskocen: TenderId i LotId vec obradjeni.")
            continue

        processed_zip_keys.add(zip_key)

        # Provereno na portalu: ovaj tender nema ZIP dokumentaciju.
        if tender_id in TENDERS_WITHOUT_ZIP:
            zip_unavailable += 1
            print("  ZIP nije dostupan: provereno na portalu, ne postoji.")
            add_result(
                results, tender_id, lot_id, "ZIP",
                "not_available",
                "Provereno na portalu: ZIP dokumentacija ne postoji",
            )
            continue

        zip_file = tender_dir / (
            f"dokumentacija_partija_{lot_label}_{lot_id}.zip"
        )

        if is_valid_file(zip_file, "zip"):
            zip_existing += 1
            print(f"  ZIP vec postoji: {zip_file.name}")
            add_result(
                results, tender_id, lot_id, "ZIP",
                "already_exists", zip_file.name,
            )

        else:
            zip_params = {
                "entityId": tender_id,
                "objectMetaId": 1,
                "documentGroupId": 19,
                "associationTypeId": 2,
                "primaryAssociation": f"{lot_id}#2",
                "userToken": TOKEN,
            }

            success, saved_path, result = download_file(
                zip_params,
                zip_file.with_suffix(""),
                "zip",
            )

            if success:
                if result == "already_exists":
                    zip_existing += 1
                    print(f"  ZIP vec postoji: {saved_path.name}")
                    add_result(
                        results, tender_id, lot_id, "ZIP",
                        "already_exists", saved_path.name,
                    )
                else:
                    zip_downloaded += 1
                    print(f"  ZIP preuzet: {saved_path.name}")
                    add_result(
                        results, tender_id, lot_id, "ZIP",
                        "downloaded", saved_path.name,
                    )
            elif result.startswith("not_available:"):
                zip_unavailable += 1
                print(f"  ZIP nije dostupan: {result}")
                add_result(
                    results, tender_id, lot_id, "ZIP",
                    "not_available", result,
                )
            else:
                zip_errors += 1
                print(f"  ZIP GRESKA: {result}")
                add_result(
                    results, tender_id, lot_id, "ZIP",
                    "error", result,
                )

            time.sleep(DELAY)


# ==================================================
# SAVE REPORT
# ==================================================

if results:
    save_report(results)


# ==================================================
# FINAL REPORT
# ==================================================

print("\n")
print("=" * 65)
print("PREUZIMANJE ZAVRSENO")
print("=" * 65)

print(f"Broj redova u JSON-u:       {len(records)}")
print(f"Broj tendera:               {len(tenders)}")

print("-" * 65)
print("ODLUKE O DODELI UGOVORA")
print(f"Preuzeto:                   {decision_downloaded}")
print(f"Vec postoji:                {decision_existing}")
print(f"Nije dostupno:              {decision_unavailable}")
print(f"Preskoceno:                 {decision_skipped}")
print(f"Greske:                     {decision_errors}")

print("-" * 65)
print("ZIP DOKUMENTACIJA")
print(f"Preuzeto:                   {zip_downloaded}")
print(f"Vec postoji:                {zip_existing}")
print(f"Nije dostupno:              {zip_unavailable}")
print(f"Preskoceno:                 {zip_skipped}")
print(f"Greske:                     {zip_errors}")

print("-" * 65)
print(f"Ukupno gresaka:             {decision_errors + zip_errors}")
print(f"Izvestaj:                   {(OUTPUT_DIR / 'download_report.csv').resolve()}")
print(f"Rezultati:                  {OUTPUT_DIR.resolve()}")
print("=" * 65)
