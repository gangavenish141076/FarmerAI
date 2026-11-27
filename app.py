import json
import sqlite3
import hashlib
import secrets
from datetime import datetime
from pathlib import Path

import pandas as pd
import requests
import streamlit as st

APP_DIR = Path(__file__).parent
DB_PATH = APP_DIR / "farmer_ai.db"
CROP_DATA = json.loads((APP_DIR / "crop_data.json").read_text(encoding="utf-8"))

st.set_page_config(page_title="FARMER AI", page_icon="🌱", layout="wide")

SOIL_TYPES = [
    "Black Soil / Regur Soil", "Red Soil", "Alluvial Soil", "Sandy Soil",
    "Clay Soil", "Loamy Soil", "Laterite Soil", "Saline Soil",
    "Desert Soil", "Peaty Soil", "Silty Soil", "Other / Not Sure"
]
FERTILITY_OPTIONS = ["Fertile", "Moderately Fertile", "Less Fertile", "Not Sure"]
DRAINAGE_OPTIONS = ["Good", "Moderate", "Poor", "Not Sure"]
WATER_LEVELS = ["Very Low", "Low", "Medium", "High", "Very High"]
WATER_SOURCES = ["Rainwater", "Dam", "Borewell", "Canal", "River", "Lake / Pond", "Other"]
SUPPLY_PERIODS = [
    "Available throughout the season",
    "Available only during certain periods",
    "Seasonal or uncertain supply"
]
SEASONS = ["Kharif", "Rabi", "Zaid"]
STATES = sorted({s for crop in CROP_DATA for s in crop.get("suitable_states", [])} |
                {"Andhra Pradesh", "Assam", "Bihar", "Chhattisgarh", "Gujarat",
                 "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala",
                 "Madhya Pradesh", "Maharashtra", "Odisha", "Punjab", "Rajasthan",
                 "Tamil Nadu", "Telangana", "Uttar Pradesh", "Uttarakhand", "West Bengal"})

WEIGHTS = {
    "soil_type": 25, "season": 20, "water_availability": 22,
    "temperature": 12, "rainfall": 10,
    "humidity_drainage_fertility": 6, "region": 5
}
WATER_ORDER = {"Very Low": 1, "Low": 2, "Medium": 3, "High": 4, "Very High": 5}


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS farmers (
            username TEXT PRIMARY KEY, display_name TEXT NOT NULL, salt TEXT NOT NULL,
            password_hash TEXT NOT NULL, created_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL,
            created_at TEXT NOT NULL, input_json TEXT NOT NULL, result_json TEXT NOT NULL
        )""")


def hash_password(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 180000).hex()


def register_farmer(name, password):
    username = name.strip().lower()
    if not username or len(password) < 6:
        return False, "Enter your name and a password of at least 6 characters."
    salt = secrets.token_hex(16)
    try:
        with db() as conn:
            conn.execute(
                "INSERT INTO farmers VALUES (?, ?, ?, ?, ?)",
                (username, name.strip(), salt, hash_password(password, salt),
                 datetime.now().isoformat(timespec="seconds"))
            )
        return True, "Account created. Please log in."
    except sqlite3.IntegrityError:
        return False, "An account with this farmer name already exists."


def login_farmer(name, password):
    username = name.strip().lower()
    with db() as conn:
        row = conn.execute("SELECT * FROM farmers WHERE username=?", (username,)).fetchone()
    if row and secrets.compare_digest(hash_password(password, row["salt"]), row["password_hash"]):
        return row["display_name"]
    return None


def save_history(username, farmer_input, result):
    with db() as conn:
        conn.execute(
            "INSERT INTO history (username, created_at, input_json, result_json) VALUES (?, ?, ?, ?)",
            (username, datetime.now().isoformat(timespec="seconds"),
             json.dumps(farmer_input), json.dumps(result))
        )


def get_history(username):
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM history WHERE username=? ORDER BY id DESC", (username,)
        ).fetchall()
    return rows


def score_range(value, minimum, maximum):
    if minimum is None or maximum is None:
        return 0.5, "Not verified (neutral)"
    if minimum <= value <= maximum:
        return 1.0, f"Optimal ({minimum}–{maximum})"
    margin = max(maximum - minimum, 1) * 0.25
    if minimum - margin <= value <= maximum + margin:
        return 0.55, f"Marginal (preferred {minimum}–{maximum})"
    return 0.1, f"Outside preferred range ({minimum}–{maximum})"


def score_water(level, requirement, supply_period):
    available = WATER_ORDER.get(level, 3)
    needed = WATER_ORDER.get(requirement, 3)
    diff = available - needed
    precautions = []
    if diff >= 0:
        score = 1.0 if diff <= 1 else 0.85
        label = f"Suitable (available: {level}, needed: {requirement})"
        if diff >= 2:
            precautions.append("Water availability is higher than crop demand; avoid over-irrigation.")
    elif diff == -1:
        score = 0.55
        label = f"Tight (available: {level}, needed: {requirement})"
        precautions.append("Water is slightly below ideal; consider drip irrigation and mulching.")
    else:
        score = 0.05
        label = f"Insufficient (available: {level}, needed: {requirement})"
        precautions.append("Severe water deficit: this crop needs more water than currently available.")
    if supply_period == "Seasonal or uncertain supply" and needed >= 4:
        score = max(0.1, score - 0.35)
        precautions.append("Uncertain supply increases risk for water-intensive crops.")
    elif supply_period == "Available only during certain periods" and needed >= 4:
        score = max(0.2, score - 0.2)
        precautions.append("Intermittent water supply may stress the crop during peak growth.")
    return score, label, precautions


def recommend(farmer):
    recommendations = []
    warnings = []
    for crop in CROP_DATA:
        if farmer["season"] not in crop.get("suitable_seasons", []):
            continue

        reasons, precautions = [], []
        reasons.append(f"Suitable for the {farmer['season']} season.")

        if farmer["soil_type"] == "Other / Not Sure":
            soil_score, soil_label = 0.5, "Unverified soil type"
        elif farmer["soil_type"] in crop.get("suitable_soil_types", []):
            soil_score, soil_label = 1.0, f"Suitable ({farmer['soil_type']})"
            reasons.append(f"{farmer['soil_type']} matches the crop's listed soil preferences.")
        else:
            soil_score, soil_label = 0.15, f"Not ideal for {farmer['soil_type']}"
            preferred = ", ".join(crop.get("suitable_soil_types", []))
            precautions.append(f"Preferred soil types: {preferred}.")

        water_score, water_label, water_notes = score_water(
            farmer["water_availability"], crop.get("water_requirement", "Medium"),
            farmer["water_supply_period"]
        )
        precautions.extend(water_notes)
        if water_score >= 0.8:
            reasons.append(f"Water availability via {farmer['water_source']} meets the listed demand.")

        temp_score, temp_label = score_range(
            farmer["temperature"], crop.get("temperature_min_c"), crop.get("temperature_max_c"))
        rain_score, rain_label = score_range(
            farmer["rainfall"], crop.get("rainfall_min_mm"), crop.get("rainfall_max_mm"))
        humidity_score, humidity_label = score_range(
            farmer["humidity"], crop.get("humidity_min_percent"), crop.get("humidity_max_percent"))

        if temp_score == 1:
            reasons.append("Entered temperature is within the crop's preferred range.")
        elif temp_score < 0.5:
            precautions.append(f"Temperature is outside the preferred range: {temp_label}.")
        if rain_score < 0.5 and farmer["water_source"] == "Rainwater":
            precautions.append("Rainfall is outside the listed range and the field relies on rainwater.")

        aux_scores = [humidity_score]
        if farmer["soil_drainage"] != "Not Sure":
            if farmer["soil_drainage"] in crop.get("soil_drainage_requirements", []):
                aux_scores.append(1.0)
                reasons.append("Soil drainage matches the crop's listed requirements.")
            else:
                aux_scores.append(0.2)
                precautions.append("Entered drainage differs from the crop's preferred drainage.")
        if farmer["soil_fertility"] != "Not Sure":
            if farmer["soil_fertility"] in crop.get("soil_fertility_requirements", []):
                aux_scores.append(1.0)
            else:
                aux_scores.append(0.45)
                precautions.append("Soil fertility may need improvement; seek local soil-management advice.")
        aux_score = sum(aux_scores) / len(aux_scores)

        if farmer["district"].strip() in crop.get("suitable_districts", []):
            region_score, region_label = 1.0, f"District listed: {farmer['district']}"
        elif farmer["state"] in crop.get("suitable_states", []):
            region_score, region_label = 0.8, f"State-level match: {farmer['state']}"
            reasons.append(f"The crop is listed as commonly grown in {farmer['state']}.")
        else:
            region_score, region_label = 0.35, f"State not listed: {farmer['state']}"
            precautions.append("Confirm local suitability with your district Krishi Vigyan Kendra (KVK).")

        score = round((
            soil_score * WEIGHTS["soil_type"] +
            WEIGHTS["season"] +
            water_score * WEIGHTS["water_availability"] +
            temp_score * WEIGHTS["temperature"] +
            rain_score * WEIGHTS["rainfall"] +
            aux_score * WEIGHTS["humidity_drainage_fertility"] +
            region_score * WEIGHTS["region"]
        ), 1)

        if score < 45 or (soil_score < 0.2 and water_score < 0.2):
            continue

        recommendations.append({
            "crop_name": crop["crop_name"],
            "score": score,
            "water_requirement": crop.get("water_requirement", "Not specified"),
            "soil_match": soil_label,
            "water_match": water_label,
            "temperature_match": temp_label,
            "rainfall_match": rain_label,
            "humidity_match": humidity_label,
            "region_match": region_label,
            "reasons": reasons,
            "precautions": precautions,
            "irrigation_guidance": crop.get("irrigation_guidance", "Not available"),
            "cultivation_notes": crop.get("cultivation_notes", "Not available"),
            "sources": crop.get("sources", [])
        })

    recommendations.sort(key=lambda item: item["score"], reverse=True)
    if farmer["soil_type"] == "Other / Not Sure":
        warnings.append("Soil type is unknown. Soil suitability is scored neutrally; ask your local KVK to identify it.")
    return {
        "recommendations": recommendations[:5],
        "warnings": warnings,
        "message": ("Recommendations are ranked using transparent rules, not a trained machine-learning model."
                    if recommendations else
                    "No crop met the minimum suitability score for these inputs. Review the inputs and consult your local KVK.")
    }


def get_weather(place, state):
    url = "https://geocoding-api.open-meteo.com/v1/search"
    geo = requests.get(url, params={"name": place, "count": 5, "language": "en", "format": "json"}, timeout=15)
    geo.raise_for_status()
    matches = [x for x in geo.json().get("results", []) if x.get("country_code") == "IN"]
    if not matches:
        raise ValueError("Location not found. Try a nearby town or enter weather manually.")
    match = next((x for x in matches if state.lower() in x.get("admin1", "").lower()), matches[0])
    weather = requests.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": match["latitude"], "longitude": match["longitude"],
            "current": "temperature_2m,relative_humidity_2m,precipitation,weather_code,wind_speed_10m",
            "timezone": "Asia/Kolkata"
        }, timeout=15
    )
    weather.raise_for_status()
    current = weather.json().get("current", {})
    return {
        "location": f"{match['name']}, {match.get('admin1', '')}",
        "temperature": current.get("temperature_2m", 28.0),
        "humidity": current.get("relative_humidity_2m", 60),
        "rainfall": current.get("precipitation", 0.0),
        "wind": current.get("wind_speed_10m", 0.0),
        "condition_code": current.get("weather_code", "N/A")
    }


def login_screen():
    st.title("🌱 FARMER AI")
    st.subheader("Smart Crop Advisory System")
    st.write("Smart Farming, Better Decisions, Stronger Farmers")
    login_tab, register_tab = st.tabs(["Farmer Login", "Create Account"])
    with login_tab:
        with st.form("login_form"):
            name = st.text_input("Farmer name")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Login", use_container_width=True)
        if submitted:
            display_name = login_farmer(name, password)
            if display_name:
                st.session_state.user = display_name
                st.rerun()
            else:
                st.error("Invalid farmer name or password.")
    with register_tab:
        with st.form("register_form"):
            new_name = st.text_input("Farmer name", key="register_name")
            new_password = st.text_input("Create password (minimum 6 characters)", type="password")
            confirm = st.text_input("Confirm password", type="password")
            submitted = st.form_submit_button("Create account", use_container_width=True)
        if submitted:
            if new_password != confirm:
                st.error("Passwords do not match.")
            else:
                ok, message = register_farmer(new_name, new_password)
                (st.success if ok else st.error)(message)


def main_app():
    st.sidebar.title("🌱 FARMER AI")
    st.sidebar.caption(f"Welcome, {st.session_state.user}")
    page = st.sidebar.radio("Navigation", [
        "Dashboard", "Crop Recommendation", "Crop Information",
        "Weather Information", "Recommendation History", "About"
    ])
    if st.sidebar.button("Logout"):
        st.session_state.pop("user", None)
        st.rerun()

    if page == "Dashboard":
        st.title("Farmer Dashboard")
        history = get_history(st.session_state.user.lower())
        c1, c2, c3 = st.columns(3)
        c1.metric("Crop database", f"{len(CROP_DATA)} crops")
        c2.metric("Saved advisories", len(history))
        c3.metric("Seasons", "Kharif • Rabi • Zaid")
        st.subheader("How FARMER AI works")
        st.write("Enter your soil type, season, water source and availability, location and weather. "
                 "The rule-based engine compares your field details with the crop knowledge base.")
        st.info("Recommendations are advisory guidance. Confirm seed variety and sowing decisions with your local KVK.")
        st.subheader("Popular crops in the database")
        st.dataframe(pd.DataFrame([{
            "Crop": c["crop_name"], "Seasons": ", ".join(c.get("suitable_seasons", [])),
            "Water need": c.get("water_requirement", ""),
            "Soil types": ", ".join(c.get("suitable_soil_types", []))
        } for c in CROP_DATA]), use_container_width=True, hide_index=True)

    elif page == "Crop Recommendation":
        st.title("🌾 Crop Recommendation")
        st.caption("Fill in your farm details. Fields marked with * are required.")
        with st.form("recommendation_form"):
            a, b = st.columns(2)
            with a:
                state = st.selectbox("State *", STATES, index=STATES.index("Gujarat"))
                district = st.text_input("District", "Rajkot")
                village = st.text_input("Village (optional)")
                soil = st.selectbox("Soil type *", SOIL_TYPES)
                fertility = st.selectbox("Soil fertility", FERTILITY_OPTIONS, index=1)
                drainage = st.selectbox("Soil drainage", DRAINAGE_OPTIONS, index=1)
            with b:
                season = st.selectbox("Farming season *", SEASONS)
                water_source = st.selectbox("Water source *", WATER_SOURCES)
                water_level = st.select_slider("Water availability *", options=WATER_LEVELS, value="Medium")
                supply = st.selectbox("Water supply period", SUPPLY_PERIODS)
                temperature = st.number_input("Temperature (°C) *", min_value=-5.0, max_value=55.0, value=28.0)
                rainfall = st.number_input("Expected seasonal rainfall (mm) *", min_value=0.0, max_value=5000.0, value=600.0)
                humidity = st.number_input("Relative humidity (%) *", min_value=0, max_value=100, value=60)
            submitted = st.form_submit_button("Get crop recommendations", type="primary", use_container_width=True)
        if submitted:
            farmer = {
                "state": state, "district": district, "village": village,
                "soil_type": soil, "soil_fertility": fertility, "soil_drainage": drainage,
                "season": season, "water_source": water_source,
                "water_availability": water_level, "water_supply_period": supply,
                "temperature": temperature, "rainfall": rainfall, "humidity": humidity
            }
            result = recommend(farmer)
            save_history(st.session_state.user.lower(), farmer, result)
            st.session_state.last_result = result
            st.session_state.last_input = farmer
        if "last_result" in st.session_state:
            result = st.session_state.last_result
            st.subheader("Your recommended crops")
            st.write(result["message"])
            for warning in result["warnings"]:
                st.warning(warning)
            if result["recommendations"]:
                top = result["recommendations"][0]
                st.success(f"Top match: {top['crop_name']} — {top['score']}% suitability score")
                st.bar_chart(pd.DataFrame([
                    {"Crop": x["crop_name"], "Suitability score": x["score"]}
                    for x in result["recommendations"]
                ]).set_index("Crop"))
                for item in result["recommendations"]:
                    with st.expander(f"{item['crop_name']} — {item['score']}%"):
                        st.write(f"**Water requirement:** {item['water_requirement']}")
                        st.write(f"**Soil:** {item['soil_match']}")
                        st.write(f"**Water:** {item['water_match']}")
                        st.write(f"**Weather:** temperature {item['temperature_match']}; rainfall {item['rainfall_match']}")
                        st.write(f"**Region:** {item['region_match']}")
                        st.markdown("**Why it is recommended**")
                        for reason in item["reasons"]:
                            st.write(f"• {reason}")
                        if item["precautions"]:
                            st.markdown("**Precautions**")
                            for note in item["precautions"]:
                                st.warning(note)
                        st.markdown("**Irrigation guidance**")
                        st.write(item["irrigation_guidance"])
                        st.write(item["cultivation_notes"])
            st.caption("Advisory notice: consult your local Krishi Vigyan Kendra (KVK) or agriculture extension officer before major sowing or investment decisions.")

    elif page == "Crop Information":
        st.title("📚 Crop Information Guide")
        names = [c["crop_name"] for c in CROP_DATA]
        selected = st.selectbox("Choose a crop", names)
        crop = next(c for c in CROP_DATA if c["crop_name"] == selected)
        st.subheader(crop["crop_name"])
        x, y, z = st.columns(3)
        x.metric("Water requirement", crop.get("water_requirement", "N/A"))
        y.metric("Temperature", f"{crop.get('temperature_min_c', '?')}–{crop.get('temperature_max_c', '?')} °C")
        z.metric("Rainfall", f"{crop.get('rainfall_min_mm', '?')}–{crop.get('rainfall_max_mm', '?')} mm")
        st.write("**Suitable seasons:**", ", ".join(crop.get("suitable_seasons", [])))
        st.write("**Suitable soil:**", ", ".join(crop.get("suitable_soil_types", [])))
        st.write("**Water sources:**", ", ".join(crop.get("water_sources", [])))
        st.write("**Suitable states:**", ", ".join(crop.get("suitable_states", [])))
        st.write("**Irrigation guidance:**", crop.get("irrigation_guidance", "Not available"))
        st.write("**Cultivation notes:**", crop.get("cultivation_notes", "Not available"))
        st.caption("Knowledge-base source references are shown as listed in the supplied project data; verify local recommendations with KVK.")
        for src in crop.get("sources", []):
            st.write("•", src)

    elif page == "Weather Information":
        st.title("☀️ Weather Information")
        st.write("Fetch current weather from Open-Meteo. Internet connection is required.")
        place = st.text_input("Town / district", "Rajkot")
        state = st.selectbox("State", STATES, index=STATES.index("Gujarat"))
        if st.button("Fetch live weather", type="primary"):
            try:
                weather = get_weather(place, state)
                st.session_state.weather = weather
            except Exception as e:
                st.error(f"Could not fetch weather: {e}")
        if "weather" in st.session_state:
            w = st.session_state.weather
            st.subheader(w["location"])
            a, b, c, d = st.columns(4)
            a.metric("Temperature", f"{w['temperature']} °C")
            b.metric("Humidity", f"{w['humidity']}%")
            c.metric("Precipitation now", f"{w['rainfall']} mm")
            d.metric("Wind", f"{w['wind']} km/h")
            st.caption("Source: Open-Meteo. Current precipitation is not the same as total seasonal rainfall.")

    elif page == "Recommendation History":
        st.title("🕘 Recommendation History")
        rows = get_history(st.session_state.user.lower())
        if not rows:
            st.info("No saved recommendations yet.")
        else:
            for row in rows:
                result = json.loads(row["result_json"])
                inp = json.loads(row["input_json"])
                best = result["recommendations"][0]["crop_name"] if result["recommendations"] else "No match"
                with st.expander(f"{row['created_at'][:16]} — {best}"):
                    st.write(f"Season: {inp['season']} | Soil: {inp['soil_type']} | Water: {inp['water_availability']} ({inp['water_source']})")
                    st.json(result["recommendations"][:5])
                    if st.button("Delete this record", key=f"delete_{row['id']}"):
                        with db() as conn:
                            conn.execute("DELETE FROM history WHERE id=? AND username=?",
                                         (row["id"], st.session_state.user.lower()))
                        st.rerun()
            if st.button("Clear my entire history"):
                with db() as conn:
                    conn.execute("DELETE FROM history WHERE username=?", (st.session_state.user.lower(),))
                st.rerun()

    elif page == "About":
        st.title("About FARMER AI")
        st.subheader("Smart Crop Advisory System for Small and Marginal Farmers")
        st.write("FARMER AI helps farmers compare their field conditions with a crop knowledge base.")
        st.markdown("""
        **Main inputs**
        - Soil category, fertility and drainage
        - Kharif, Rabi or Zaid season
        - Water source, availability and supply reliability
        - State, district, temperature, rainfall and humidity

        **How recommendations are calculated**

        The application uses a transparent weighted rule-based scoring method. Season is a filter; soil, water, weather and region contribute to a suitability score. This is not a trained AI/ML prediction model.

        **Important:** Data and rules are an educational project knowledge base. They are not a substitute for local agronomic advice. Confirm recommendations with your Krishi Vigyan Kendra (KVK).
        """)
        st.write("Project: FARMER AI — Smart Farming, Better Decisions, Stronger Farmers")


def run():
    init_db()
    if "user" not in st.session_state:
        login_screen()
    else:
        main_app()


if __name__ == "__main__":
    run()
