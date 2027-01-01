# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the Bot

```bash
python -m pip install -r requirements.txt
python bot.py
```

Required `.env` variables:
```
DISCORD_TOKEN=...
GOOGLE_SHEET_ID=...
GOOGLE_CREDS_FILE=credentials.json   # defaults to credentials.json
REPAIR_CHANNEL_NAME=repairs          # defaults to "repairs"
```

`credentials.json` must be a Google Service Account key with Editor access to the target Sheet.

## Architecture

Two-file structure: `bot.py` handles Discord slash commands and `sheets.py` manages all Google Sheets I/O.

**`bot.py`** — `RepairBot(discord.Client)` holds a `SheetsClient` instance and registers four slash commands: `/shipment`, `/received`, `/fix`, `/status`. All commands are restricted to a single channel (`REPAIR_CHANNEL_NAME`). Commands defer the response immediately (since Sheets API calls are slow) then use `followup.send`.

**`sheets.py`** — `SheetsClient` wraps the Google Sheets v4 API. On init it auto-creates the three tabs (`Repairs`, `Fixed`, `Shipments`) if missing and ensures headers are in place. All reads go through `_get_rows(tab)` which fetches the entire tab as a list of lists. Row numbers are 1-based (matching the Sheets API).

**Data flow for `/fix`:** The completed REP row is appended to the `Fixed` tab, then the original row is deleted from `Repairs` using `batchUpdate` (requires a sheet `sheetId`, not the tab name). If no REP rows remain for that SHP, the shipment status is set to `Дууссан` (Done).

**ID generation** (`_next_id`): Scans existing rows for the highest numeric suffix and increments by 1, zero-padded to 4 digits (e.g. `REP-0007`). For REP IDs, both `Repairs` and `Fixed` tabs are scanned to avoid collisions.

## Google Sheet Schema

| Tab | Key columns |
|-----|-------------|
| `Repairs` | REP ID, SHP ID, Branch, Item, Qty, Reporter, Date, Status |
| `Fixed` | REP ID, SHP ID, Branch, Item, Qty, Reporter, Rep-Date, Fixer, Fix-Date, Notes |
| `Shipments` | SHP ID, Branch, Reporter, Date, Status, Receiver, Received-Date, Notes |

Column indices are defined as module-level constants (`R_ID`, `S_STATUS`, etc.) — use these rather than raw integers when editing `sheets.py`.

## Менежерийн ажил (`/irts`, `/tootsoo`, `/toollogo`, `/checklist`)

- `IRTS_SHEET_ID` — `Ажилчид` (гараар: нэр, салбар, үүрэг, өдрийн/оройн тогтмол цаг, цагийн үнэлгээ (Excel-ийн "унаа хоол"), данс, идэвхтэй),
  `Ирц YYYY-MM` (админ `/irts`-аар нэрээр бүртгэнэ), `/tootsoo` → салбар бүрт `{салбар} YYYY-MM (16-31)` таб, заал/үйлчлэгч `Заалны ажилчид`, `Үйлчлэгч эгч нар` табд салбараараа (7-р сарын Excel-ийн хэлбэр).
- `/irts` → «🕒 Өөр цаг»: хүн бүрт `12` эсвэл `9-21` (`parse_hours`); Ирцийн Тайлбарт `өөр цаг: …`. Тэр өдөр аль хэдийн бүртгэсэн бол цагийг нь засна, v3-ийн бодит цагийг хөндөхгүй.
- `TOOLLOGO_SHEET_ID` — `Checklist` (ажлын жагсаалт, гараар), `Checklist YYYY-MM`, `Тооллого YYYY-MM`, `Агуулах-{салбар}` (үлдэгдэл). Тооллого агуулахыг тоолсон тоогоор тавина; `TOOLLOGO_CHANNEL_ID` сувагт л, салбарыг сонгоно.
- Хоосон бол `GOOGLE_REPORT_SHEET_ID` руу бичнэ. Мэдэгдэл `TULGALT_CHANNEL_ID` сувагт очно. Шалгалт: `test_manager.py`.

## v3 ээлжийн мэдэгдэл (`v3.py`)

Минут тутам v3-ийн Mongo-оос хаагдсан ээлжийг уншиж `TULGALT_CHANNEL_ID` сувагт орлого + ажилласан цагийг илгээж, `Ирц`-д бодит цагийг бичнэ.
`V3_MONGODB_URI` (зөвхөн унших эрх) хоосон бол унтраалттай. `V3_STAFF_MAP` (`нэвтрэх нэр=Ажилчид табын нэр`)-д байхгүй админы цаг бичигдэхгүй.
17 цагаас урт ээлжийг Ирцэд бичихгүй. Давхардал: мессежийн footer болон Ирцийн Тайлбарт `v3:<shiftId>`. Хуучин VTMS (`vtms.py`) тусдаа систем.
v3-ийн `AdminSessionLog` ("үнэгүй" цаг) = админ бэлэн/картаар мөнгөө аваад өгсөн цаг → орлогод орно; `/haalt`-ын бэлэн+карт+qpay+зардалтай тулгана.

Өглөөний тайлан (`DAILY_AT` = 10:30): өчигдрийн 10:30-аас хойш хаагдсан ээлжүүд, VTMS + v3 салбарууд (`daily_totals`).

## Хаалтын өдөр (`/haalt`)

15:00-аас өмнө (`HAALT_CUTOFF`) хаасан хаалт өмнөх өдрийн тооцоонд орно (09:00-д хаасан шөнийн ээлж → эхэлсэн өдөр). `Тооцоо-{салбар}` S багана = бүртгэсэн цаг;
S хоосон Орой мөр нь хуучин (хаасан өдрөөрөө бичигдсэн) тул `_haalt_row_day` уншихдаа 1 хоног ухраана — sheet-ийн хуучин мөрийг засах хэрэггүй.
Нэг өдөр, ээлжид дахин `/haalt` → эхлээд асууна: «Засвар» (шалтгаантай; хуучин дүн `Хаалт засвар` табд, тооцоонд зөвхөн шинэ нь) эсвэл өөр нэртэй бол «Тусдаа хаалт» (шинэ мөр, нийлнэ).
