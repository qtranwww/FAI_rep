Local prototype using FSU publication data from OpenAlex.

## Requirements

- Node.js and npm
- Python 3.9+
- MySQL 8
- A free OpenAlex API key

## Install

```powershell
npm install
python -m pip install -r backend/requirements.txt
```

## Import data

Run once from the project directory:

```powershell
python -m backend.import_openalex
```

Enter the OpenAlex API key and MySQL root password when prompted. This creates the local MySQL database `fsu_openalex` and imports FSU works published from 2020 through 2025.

## Run

Terminal 1:

```powershell
python -m backend.app
```

Terminal 2:

```powershell
npm run dev
```

Open the Vite URL shown in the terminal and submit:

```text
demo
```

## Check the database

From the project directory:

```powershell
& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -u root -p fsu_openalex
```

At the MySQL prompt:

```sql
source backend/sql/verify_publication_counts.sql;
```

The latest import should have status `completed`, and the yearly counts should match.

## Current scope

- Uses the local OpenAlex snapshot.
