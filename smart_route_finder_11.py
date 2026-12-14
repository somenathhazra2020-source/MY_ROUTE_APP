# ================================================================
# SMART ROUTE FINDER 11.0 — MULTI-MODAL SMART ROUTING
# Durgapur • West Bengal • India
#
# Supported routing:
#   Car                 -> OSRM driving
#   Motorcycle          -> Valhalla auto profile (car-road proxy)
#   Ambulance            -> Valhalla auto profile (no emergency priority)
#   Fire service         -> Valhalla auto profile (no emergency priority)
#   Bicycle              -> Valhalla bicycle
#   Walking              -> Valhalla pedestrian
#
# Bus and train:
#   Displayed as selectable modes, but require a regional GTFS/
#   transit-routing provider. The app does not fabricate public-transit
#   journeys. Configure an OpenTripPlanner/GTFS provider to enable them.
#
# Traffic:
#   No live traffic is claimed. ETA is a routing-engine estimate.
# ================================================================

import math
import time
from datetime import datetime
from urllib.parse import quote

import folium
import pandas as pd
import requests
import streamlit as st
from streamlit_folium import st_folium

# --------------------------- CONFIG ---------------------------

st.set_page_config(
    page_title="Smart Route Finder 11.0",
    page_icon="🧭",
    layout="wide",
    initial_sidebar_state="expanded",
)

PHOTON_URL = "https://photon.komoot.io/api/"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OSRM_URL = "https://router.project-osrm.org/route/v1/driving"
VALHALLA_URL = "https://valhalla1.openstreetmap.de/route"
HEADERS = {
    "User-Agent": "SmartRouteFinder/11.0 (OpenStreetMap routing application)"
}
TIMEOUT = 45

st.markdown(
    """
    <style>
    .block-container {padding-top:1.2rem;padding-bottom:2rem}
    .hero {padding:1.3rem 1.5rem;border-radius:18px;
      background:linear-gradient(115deg,#10294a,#104b50);
      border:1px solid #326276;margin-bottom:1rem}
    .hero h1 {color:white;margin:0}
    .hero p {color:#d3e9f1;margin:.4rem 0 0}
    </style>
    """,
    unsafe_allow_html=True,
)
st.markdown(
    """
    <div class="hero">
      <h1>🧭 SMART ROUTE FINDER 11.0</h1>
      <p>Multi-modal road routing • Advanced route preferences • Durgapur to India</p>
    </div>
    """,
    unsafe_allow_html=True,
)

# --------------------------- HELPERS ---------------------------

def fmt_distance(metres):
    return f"{metres / 1000:.2f} km"


def fmt_time(seconds):
    minutes = max(1, round(seconds / 60))
    hours, mins = divmod(minutes, 60)
    return f"{hours} hr {mins} min" if hours else f"{mins} min"


def decode_polyline(encoded, precision=6):
    """Decode Valhalla's encoded polyline into (lat, lon) points."""
    coords = []
    index = 0
    lat = 0
    lon = 0
    factor = 10 ** precision

    while index < len(encoded):
        values = []
        for _ in range(2):
            result = 0
            shift = 0
            while True:
                if index >= len(encoded):
                    raise ValueError("Invalid route geometry returned by routing service.")
                b = ord(encoded[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else (result >> 1)
            values.append(delta)

        lat += values[0]
        lon += values[1]
        coords.append((lat / factor, lon / factor))
    return coords


@st.cache_data(ttl=86400, show_spinner=False)
def geocode(query):
    """Photon first, then Nominatim. Returns None if no match exists."""
    query = query.strip()
    if not query:
        return None

    # Accept explicit latitude,longitude input.
    try:
        parts = [float(p.strip()) for p in query.split(",")]
        if len(parts) == 2 and -90 <= parts[0] <= 90 and -180 <= parts[1] <= 180:
            return {
                "lat": parts[0],
                "lon": parts[1],
                "name": f"{parts[0]:.6f}, {parts[1]:.6f}",
                "source": "Coordinates entered by user",
            }
    except (ValueError, TypeError):
        pass

    photon_params = {"q": query, "limit": 5, "lang": "en"}
    try:
        r = requests.get(PHOTON_URL, params=photon_params, headers=HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
        features = r.json().get("features", [])
        if features:
            # Prefer Indian results where country metadata is present.
            chosen = features[0]
            for feature in features:
                props = feature.get("properties", {})
                country = (props.get("country") or "").lower()
                if country in ("india", "in"):
                    chosen = feature
                    break
            props = chosen.get("properties", {})
            lon, lat = chosen["geometry"]["coordinates"][:2]
            label_parts = [
                props.get("name"),
                props.get("street"),
                props.get("district"),
                props.get("city"),
                props.get("state"),
                props.get("country"),
            ]
            label = ", ".join(dict.fromkeys(x for x in label_parts if x))
            return {
                "lat": float(lat),
                "lon": float(lon),
                "name": label or query,
                "source": "Photon / OpenStreetMap",
            }
    except requests.RequestException:
        pass

    # Nominatim is a fallback. Keep requests slow and respectful.
    try:
        r = requests.get(
            NOMINATIM_URL,
            params={
                "q": query,
                "format": "jsonv2",
                "limit": 1,
                "addressdetails": 1,
                "countrycodes": "in",
            },
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        results = r.json()
        if results:
            item = results[0]
            return {
                "lat": float(item["lat"]),
                "lon": float(item["lon"]),
                "name": item.get("display_name", query),
                "source": "Nominatim / OpenStreetMap",
            }
    except requests.RequestException:
        pass
    return None


def osrm_route(points, alternatives=True, exclude_tolls=False, exclude_highways=False):
    coords = ";".join(f"{p['lon']},{p['lat']}" for p in points)
    params = {
        "overview": "full",
        "geometries": "geojson",
        "steps": "true",
        "alternatives": "true" if alternatives else "false",
        "continue_straight": "false",
    }
    exclusions = []
    if exclude_tolls:
        exclusions.append("toll")
    if exclude_highways:
        exclusions.append("motorway")
    if exclusions:
        params["exclude"] = ",".join(exclusions)

    response = requests.get(
        f"{OSRM_URL}/{coords}",
        params=params,
        headers=HEADERS,
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    data = response.json()
    if data.get("code") != "Ok" or not data.get("routes"):
        raise RuntimeError(data.get("message", "OSRM could not find a route."))
    return data["routes"]


def valhalla_route(points, costing, costing_options, exclude_tolls=False):
    locations = [
        {"lat": p["lat"], "lon": p["lon"], "type": "break"}
        for p in points
    ]
    costing_options = dict(costing_options)
    if exclude_tolls and costing == "auto":
        costing_options["use_tolls"] = 0.0

    body = {
        "locations": locations,
        "costing": costing,
        "costing_options": {costing: costing_options},
        "units": "kilometers",
        "language": "en",
        "directions_options": {"units": "kilometers"},
        "shape_format": "polyline6",
    }
    response = requests.get(
        VALHALLA_URL,
        params={"json": __import__("json").dumps(body, separators=(",", ":"))},
        headers=HEADERS,
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    data = response.json()
    if data.get("error") or not data.get("trip"):
        raise RuntimeError(data.get("error") or data.get("status_message") or "Valhalla could not find a route.")

    trip = data["trip"]
    summary = trip["summary"]
    shape = decode_polyline(trip["legs"][0]["shape"])
    return [{
        "distance": float(summary["length"]) * 1000,
        "duration": float(summary["time"]),
        "coords": shape,
        "legs": trip["legs"],
        "engine": "Valhalla",
    }]


def osrm_to_common(route):
    return {
        "distance": float(route["distance"]),
        "duration": float(route["duration"]),
        "coords": [(lat, lon) for lon, lat in route["geometry"]["coordinates"]],
        "legs": route.get("legs", []),
        "engine": "OSRM",
        "raw": route,
    }


def make_map(points, routes, selected):
    fmap = folium.Map(location=[points[0]["lat"], points[0]["lon"]], zoom_start=12, control_scale=True)
    colors = ["#00b894", "#f39c12", "#3498db", "#9b59b6"]
    for i, route in enumerate(routes):
        folium.PolyLine(
            route["coords"],
            color=colors[i % len(colors)],
            weight=7 if i == selected else 4,
            opacity=0.95 if i == selected else 0.55,
            tooltip=f"Route {i+1}: {fmt_distance(route['distance'])} • {fmt_time(route['duration'])}",
        ).add_to(fmap)

    for i, p in enumerate(points):
        if i == 0:
            color, label = "green", "START"
        elif i == len(points) - 1:
            color, label = "red", "DESTINATION"
        else:
            color, label = "blue", f"STOP {i}"
        folium.Marker(
            [p["lat"], p["lon"]],
            tooltip=f"{label}: {p['name']}",
            popup=p["name"],
            icon=folium.Icon(color=color, icon="map-marker", prefix="fa"),
        ).add_to(fmap)

    all_coords = [c for route in routes for c in route["coords"]]
    if all_coords:
        fmap.fit_bounds(all_coords, padding=(25, 25))
    return fmap


def get_osrm_instructions(route):
    rows = []
    n = 1
    for leg in route.get("legs", []):
        for step in leg.get("steps", []):
            m = step.get("maneuver", {})
            road = step.get("name") or step.get("ref") or "Unnamed road (no name in map data)"
            kind = (m.get("type") or "continue").replace("_", " ").title()
            modifier = (m.get("modifier") or "").replace("_", " ")
            if kind.lower() == "arrive":
                instruction = "Arrive at your destination."
            elif modifier:
                instruction = f"{kind} {modifier} onto {road}."
            else:
                instruction = f"{kind} on {road}."
            rows.append({
                "Step": n,
                "Instruction": instruction,
                "Road name": road,
                "Distance": fmt_distance(step.get("distance", 0)),
                "Estimated time": fmt_time(step.get("duration", 0)),
            })
            n += 1
    return pd.DataFrame(rows)


def google_maps_url(points, mode):
    travelmode = {
        "Car": "driving",
        "Motorcycle": "driving",
        "Ambulance": "driving",
        "Fire service": "driving",
        "Bicycle": "bicycling",
        "Walking": "walking",
        "Bus / public transport": "transit",
        "Train": "transit",
    }.get(mode, "driving")
    origin = f"{points[0]['lat']},{points[0]['lon']}"
    dest = f"{points[-1]['lat']},{points[-1]['lon']}"
    url = f"https://www.google.com/maps/dir/?api=1&origin={quote(origin)}&destination={quote(dest)}&travelmode={travelmode}"
    if len(points) > 2:
        vias = "|".join(f"{p['lat']},{p['lon']}" for p in points[1:-1])
        url += f"&waypoints={quote(vias)}"
    return url


# --------------------------- SIDEBAR ---------------------------

with st.sidebar:
    st.header("⚙️ Route configuration")
    origin_text = st.text_input("Origin", "Sagarbhanga, Durgapur, West Bengal")
    destination_text = st.text_input("Destination", "City Centre, Durgapur, West Bengal")
    via_text = st.text_area(
        "Intermediate stops (one per line)",
        placeholder="Benachity, Durgapur\nDurgapur Railway Station",
        height=90,
    )

    mode = st.selectbox(
        "Transport mode",
        [
            "Car",
            "Motorcycle",
            "Bicycle",
            "Walking",
            "Bus / public transport",
            "Train",
            "Ambulance",
            "Fire service",
        ],
    )

    st.subheader("Route optimization")
    preference = st.selectbox(
        "Route preference",
        ["Fastest", "Shortest (available alternatives)", "Balanced"],
    )
    avoid_tolls = st.checkbox("Avoid toll roads", False)
    avoid_highways = st.checkbox("Avoid highways", False)
    show_alternatives = st.checkbox("Show car route alternatives", True)

    st.subheader("Vehicle details")
    fuel_type = st.selectbox("Fuel type", ["Petrol", "Diesel", "CNG", "Electric", "Not specified"])
    mileage = st.number_input("Mileage (km/l or km/kg)", min_value=1.0, max_value=100.0, value=15.0, step=0.5)
    fuel_price = st.number_input("Fuel price (₹/litre or kg)", min_value=0.0, max_value=500.0, value=105.0, step=1.0)
    ev_consumption = st.number_input("EV consumption (kWh/100 km)", min_value=1.0, max_value=100.0, value=15.0, step=0.5)
    electricity_price = st.number_input("Electricity price (₹/kWh)", min_value=0.0, max_value=100.0, value=8.0, step=0.5)

    st.subheader("Journey options")
    traffic_buffer = st.slider("Extra time buffer (%)", 0, 100, 15, 5)
    calculate = st.button("🚦 Calculate route", type="primary", use_container_width=True)

    st.caption("Map: OpenStreetMap • Routing: OSRM / Valhalla")
    st.caption("Public routing servers have fair-use limits.")

# --------------------------- CALCULATE ---------------------------

if calculate:
    st.session_state.pop("route_result_11", None)
    queries = [origin_text.strip()]
    queries.extend(x.strip() for x in via_text.splitlines() if x.strip())
    queries.append(destination_text.strip())

    if not origin_text.strip() or not destination_text.strip():
        st.error("Enter both an origin and a destination.")
    elif len(queries) > 8:
        st.error("Use no more than 6 intermediate stops with this public demo.")
    elif mode in ("Bus / public transport", "Train"):
        st.warning(
            f"{mode} is shown as a transport option, but a reliable journey cannot be calculated "
            "without a regional public-transport timetable (GTFS) and transit-routing service. "
            "This version will not invent bus or train routes. You can open the locations in Google Maps "
            "to check available public transport."
        )
        try:
            places = [geocode(q) for q in queries]
            if all(places):
                st.link_button("Check public transport in Google Maps", google_maps_url(places, mode))
            else:
                st.info("Could not resolve every location. Try a more specific place name.")
        except Exception as e:
            st.error(f"Location search failed: {e}")
    else:
        places = []
        failed = []
        progress = st.progress(0, text="Searching for locations...")
        try:
            for i, query in enumerate(queries):
                place = geocode(query)
                if place:
                    places.append(place)
                else:
                    failed.append(query)
                progress.progress(int((i + 1) / len(queries) * 100), text=f"Finding {query}")
                if i < len(queries) - 1:
                    time.sleep(1.0)
            progress.empty()

            if failed:
                st.error("Could not locate: " + "; ".join(failed))
                st.info("Try a nearby landmark, locality, PIN code or coordinates in latitude, longitude format.")
            else:
                with st.spinner("Calculating route on the road/path network..."):
                    if mode == "Car":
                        raw_routes = osrm_route(
                            places,
                            alternatives=show_alternatives,
                            exclude_tolls=avoid_tolls,
                            exclude_highways=avoid_highways,
                        )
                        routes = [osrm_to_common(r) for r in raw_routes]
                    else:
                        # Motorcycle and emergency modes use an auto-road proxy.
                        # They are NOT special emergency/motorcycle routing profiles.
                        if mode in ("Motorcycle", "Ambulance", "Fire service"):
                            costing = "auto"
                            costing_options = {
                                "use_highways": 0.0 if avoid_highways else 1.0,
                                "use_tolls": 0.0 if avoid_tolls else 1.0,
                            }
                        elif mode == "Bicycle":
                            costing = "bicycle"
                            costing_options = {
                                "bicycle_type": "hybrid",
                                "use_roads": 0.5,
                                "use_hills": 0.5,
                            }
                        else:
                            costing = "pedestrian"
                            costing_options = {"walking_speed": 5.0}
                        routes = valhalla_route(
                            places,
                            costing=costing,
                            costing_options=costing_options,
                            exclude_tolls=avoid_tolls,
                        )

                # The route engine may return one or more alternatives.
                if preference == "Shortest (available alternatives)":
                    selected = min(range(len(routes)), key=lambda i: routes[i]["distance"])
                elif preference == "Balanced":
                    max_d = max(r["distance"] for r in routes) or 1
                    max_t = max(r["duration"] for r in routes) or 1
                    selected = min(
                        range(len(routes)),
                        key=lambda i: 0.5 * routes[i]["distance"] / max_d
                        + 0.5 * routes[i]["duration"] / max_t,
                    )
                else:
                    selected = min(range(len(routes)), key=lambda i: routes[i]["duration"])

                st.session_state["route_result_11"] = {
                    "places": places,
                    "routes": routes,
                    "selected": selected,
                    "mode": mode,
                    "preference": preference,
                    "timestamp": datetime.now().strftime("%d-%m-%Y %I:%M:%S"),
                    "fuel_type": fuel_type,
                    "mileage": mileage,
                    "fuel_price": fuel_price,
                    "ev_consumption": ev_consumption,
                    "electricity_price": electricity_price,
                    "traffic_buffer": traffic_buffer,
                }
                st.rerun()

        except requests.Timeout:
            st.error("Routing service timed out. Please retry in a moment.")
        except requests.RequestException as e:
            st.error(f"Routing service/network error: {e}")
            st.info("The public service may be busy or temporarily unavailable.")
        except Exception as e:
            st.error(f"Could not calculate this route: {e}")

# --------------------------- DISPLAY RESULTS ---------------------------

result = st.session_state.get("route_result_11")

if result:
    places = result["places"]
    routes = result["routes"]
    selected = result["selected"]
    route = routes[selected]

    # Cost estimate: only estimate liquid fuel for non-EV journeys.
    distance_km = route["distance"] / 1000
    duration_sec = route["duration"]
    adjusted_sec = duration_sec * (1 + result["traffic_buffer"] / 100)

    st.success("Route calculated using the selected routing engine.")
    st.caption(
        f"Mode: {result['mode']} • Engine: {route['engine']} • "
        f"Calculated: {result['timestamp']}"
    )

    if result["mode"] in ("Motorcycle", "Ambulance", "Fire service"):
        st.warning(
            "This mode uses an ordinary motor-vehicle route as a proxy. "
            "It does not model motorcycle-specific restrictions or emergency priority, "
            "sirens, traffic-signal pre-emption, or legal exemptions."
        )

    cols = st.columns(4)
    cols[0].metric("Road/path distance", fmt_distance(route["distance"]))
    cols[1].metric("Engine estimated time", fmt_time(duration_sec))
    cols[2].metric("Time with your buffer", fmt_time(adjusted_sec))
    cols[3].metric("Stops", str(len(places)))

    if result["fuel_type"] == "Electric":
        energy = distance_km * result["ev_consumption"] / 100
        cost = energy * result["electricity_price"]
        st.metric("Estimated energy cost", f"₹{cost:,.0f}", f"{energy:.1f} kWh")
    elif result["fuel_type"] != "Not specified":
        units = distance_km / result["mileage"]
        cost = units * result["fuel_price"]
        unit_label = "kg" if result["fuel_type"] == "CNG" else "litres"
        st.metric("Estimated fuel cost", f"₹{cost:,.0f}", f"{units:.2f} {unit_label}")

    st.subheader("🗺️ Route map")
    st_folium(make_map(places, routes, selected), height=590, use_container_width=True, returned_objects=[])

    if len(routes) > 1:
        st.subheader("Available route alternatives")
        table = pd.DataFrame([
            {
                "Route": f"Route {i+1}" + (" — Selected" if i == selected else ""),
                "Distance": fmt_distance(r["distance"]),
                "Estimated time": fmt_time(r["duration"]),
            }
            for i, r in enumerate(routes)
        ])
        st.dataframe(table, use_container_width=True, hide_index=True)

    st.subheader("📍 Journey")
    for i, p in enumerate(places):
        if i == 0:
            st.write(f"🟢 **START:** {p['name']}")
        elif i == len(places) - 1:
            st.write(f"🔴 **DESTINATION:** {p['name']}")
        else:
            st.write(f"🔵 **STOP {i}:** {p['name']}")

    st.subheader("🧭 Turn-by-turn instructions")
    if route["engine"] == "OSRM":
        directions = get_osrm_instructions(route["raw"])
    else:
        rows = []
        step_no = 1
        for leg in route.get("legs", []):
            for m in leg.get("maneuvers", []):
                road = m.get("street_names", ["Unnamed road (no name in map data)"])
                if isinstance(road, list):
                    road = ", ".join(road) if road else "Unnamed road (no name in map data)"
                rows.append({
                    "Step": step_no,
                    "Instruction": m.get("instruction", "Continue along the route."),
                    "Road name": road,
                    "Distance": f"{m.get('length', 0):.2f} km",
                    "Estimated time": fmt_time(m.get("time", 0)),
                })
                step_no += 1
        directions = pd.DataFrame(rows)

    if not directions.empty:
        st.dataframe(directions, use_container_width=True, hide_index=True)
        st.download_button(
            "⬇️ Download directions CSV",
            directions.to_csv(index=False).encode("utf-8-sig"),
            "smart_route_directions.csv",
            "text/csv",
        )
    else:
        st.info("The routing service did not return detailed maneuver instructions.")

    st.link_button("Open this journey in Google Maps", google_maps_url(places, result["mode"]))

    with st.expander("Technical details and limitations"):
        st.write({
            "routing_engine": route["engine"],
            "transport_mode": result["mode"],
            "distance_metres": round(route["distance"], 1),
            "duration_seconds": round(route["duration"], 1),
            "live_traffic_used": False,
            "traffic_buffer_is_user_estimate_only": True,
        })

else:
    st.info("Set your origin, destination and transport mode in the sidebar, then calculate a route.")
    st.subheader("Example journeys")
    st.dataframe(
        pd.DataFrame([
            ["Sagarbhanga, Durgapur", "City Centre, Durgapur"],
            ["Durgapur Railway Station", "Benachity, Durgapur"],
            ["Durgapur", "Kolkata, West Bengal"],
            ["Durgapur", "Siliguri, West Bengal"],
            ["Durgapur", "Howrah Railway Station"],
        ], columns=["Origin", "Destination"]),
        use_container_width=True,
        hide_index=True,
    )

st.divider()
st.markdown(
    """
    ### Data accuracy and service limitations

    - **Road/path data:** OpenStreetMap. Missing road names appear as unnamed roads.
    - **Car routes:** OSRM public driving router.
    - **Walking/cycling:** Valhalla public routing endpoint, when available.
    - **Motorcycle/ambulance/fire service:** ordinary auto-road routing proxy only.
    - **Bus/train:** require regional GTFS schedules and a transit router; not calculated here.
    - **Live traffic:** not included. The displayed time is a routing-engine estimate, not a live traffic ETA.
    - **Accidents, roadworks, floods and closures:** not included unless supplied by a connected data provider.
    - **Public endpoints:** community/demo services with fair-use limits and no uptime guarantee.
    """
)
st.caption("SMART ROUTE FINDER 11.0 • Streamlit • OpenStreetMap • OSRM • Valhalla")
