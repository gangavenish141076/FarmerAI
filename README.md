# FARMER AI — Python + Streamlit

A beginner-friendly Python conversion of the supplied FARMER AI React project.

## Included
- Farmer registration and login (passwords stored as salted PBKDF2 hashes)
- Crop recommendation using soil type, season, water source/availability, supply reliability, weather and state
- Crop information guide
- Optional live weather lookup using Open-Meteo (no API key required)
- SQLite recommendation history
- Dashboard and suitability chart
- Crop knowledge base extracted from the supplied project source (20 crop records)

## Run in VS Code

1. Install Python 3.10 or newer.
2. Extract this ZIP folder.
3. Open the folder in VS Code.
4. Open the VS Code terminal and run:

```bash
python -m venv .venv
```

Windows:
```bash
.venv\Scripts\activate
```

macOS/Linux:
```bash
source .venv/bin/activate
```

5. Install packages:

```bash
pip install -r requirements.txt
```

6. Start the application:

```bash
streamlit run app.py
```

7. Open the local URL shown in the terminal (usually http://localhost:8501).
8. Select **Create Account**, register a farmer name and password, then log in.

## Notes
- The recommendation engine is transparent rule-based scoring, not a trained machine-learning model.
- Current weather needs an internet connection. You can enter temperature, rainfall and humidity manually in the recommendation form.
- Open-Meteo current precipitation is not the same as total seasonal rainfall.
- District-level suitability is not assumed unless it is present in the supplied crop data.
- Consult your local Krishi Vigyan Kendra (KVK) before making major sowing or investment decisions.
- The SQLite database `farmer_ai.db` is created automatically on first run.
