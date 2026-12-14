# ============================================================
# SMART ROUTE FINDER 10.0 — REAL ROAD ROUTING EDITION
# Durgapur • West Bengal • India
# Real OpenStreetMap road network + OSRM routing
# Streamlit + Folium | Free public services | No API key
#
# IMPORTANT:
# - OSRM supplies road-network routes, road geometry, distance and ETA.
# - It does NOT supply Google Maps live traffic.
# - Public demo services have fair-use limits; do not send bulk requests.
# ============================================================

import csv
import io
import math
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from urllib.parse import quote

import folium
import pandas as pd
import requests
import streamlit as st
from streamlit_folium import st_folium

# --------------------------- APP CONFIG ---------------------------

st.set_page_config(
    page_title="Smart Route Finder 10.0",
    page_icon="🧭",
    layout="wide",
    initial_sidebar_state="expanded",
)

IST_LABEL = "India Standard Time (IST)"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OSRM_ROUTE_URL = "https://router.project-osrm.org/route/v1/driving"
OSRM_TABLE_URL = "https://router.project-osrm.org/table/v1/driving"

# Use a descriptive User-Agent. Change the contact string to your own
# project email/website before public deployment if possible.
HEADERS = {
    "User-Agent": "SmartRouteFinder/10.0 (Streamlit OpenStreetMap routing demo)"
}
REQUEST_TIMEOUT = 35

st.markdown(
    """
    <style>
    .main {background: #0b1220;}
    .block-container {padding-top: 1.2rem; padding-bottom: 2rem;}
    .hero {
        padding: 1.25rem 1.4rem; border-radius: 18px;
        background: linear-gradient(120deg,#102b50,#123d48);
        border: 1px solid #28566b; margin-bottom: 1rem;
    }
    .hero h1 {margin:0;color:#ffffff;}
    .hero p {margin:.45rem 0 0;color:#c8e3ef;}
    .small-note {font-size:.88rem;color:#a9bacb;}
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    """
    <div class="hero">
      <h1>🧭 SMART ROUTE FINDER 10.0</h1>
      <p>Real road-network routing for Durgapur, West Bengal and destinations across India</p>
    </div>
    """,
    unsafe_allow_html=True,
)

# --------------------------- HTTP HELPERS ---------------------------

@st.cache_data(ttl=60 * 60 * 24, show_spinner=False)
def geocode_place(query: str):
    """Resolve an Indian place with Photon first, then Nominatim.

    A tiny set of known Durgapur hub aliases is retained as a last-resort
    fallback for the two default example locations. These are approximate
    hub coordinates, not address-level GPS fixes.
    """
    query = (query or "").strip()
    if not query:
        return None

    # Accept latitude, longitude directly.
    try:
        parts = [float(x.strip()) for x in query.split(",")]
        if len(parts) == 2 and -90 <= parts[0] <= 90 and -180 <= parts[1] <= 180:
            return {
                "display_name": f"{parts[0]:.6f}, {parts[1]:.6f}",
                "lat": parts[0],
                "lon": parts[1],
                "type": "coordinates",
                "source": "User coordinates",
            }
    except (ValueError, TypeError):
        pass

    # Normalize common local spelling variants and add India context.
    normalized = query.replace("City Centre", "City Center").replace("city centre", "City Center")
    search_queries = [normalized]
    if "india" not in normalized.lower():
        search_queries.append(f"{normalized}, India")
    if "durgapur" in normalized.lower():
        search_queries.append(normalized.replace("Durgapur", "Durgapur, Paschim Bardhaman, West Bengal"))

    # Photon is the first geocoder; Nominatim is the independent fallback.
    # A Durgapur bias helps distinguish localities with duplicate names.
    for search_query in dict.fromkeys(search_queries):
        try:
            photon_params = {
                "q": search_query,
                "limit": 5,
                "lat": 23.52,
                "lon": 87.31,
                "lang": "en",
            }
            photon_response = requests.get(
                "https://photon.komoot.io/api/",
                params=photon_params,
                headers=HEADERS,
                timeout=15,
            )
            photon_response.raise_for_status()
            features = photon_response.json().get("features", [])
            for feature in features:
                props = feature.get("properties", {})
                country = str(props.get("country", "")).lower()
                if country and country not in {"india", "in"}:
                    continue
                coords = feature.get("geometry", {}).get("coordinates", [])
                if len(coords) < 2:
                    continue
                name_parts = [
                    props.get("name"), props.get("district"), props.get("state"), props.get("country")
                ]
                display = ", ".join(str(x) for x in name_parts if x)
                return {
                    "display_name": display or search_query,
                    "lat": float(coords[1]),
                    "lon": float(coords[0]),
                    "type": props.get("type", props.get("osm_value", "place")),
                    "source": "Photon / OpenStreetMap",
                }
        except (requests.RequestException, ValueError, KeyError, TypeError):
            pass

        try:
            nominatim_params = {
                "q": search_query,
                "format": "jsonv2",
                "limit": 3,
                "addressdetails": 1,
                "countrycodes": "in",
            }
            nom_response = requests.get(
                NOMINATIM_URL,
                params=nominatim_params,
                headers=HEADERS,
                timeout=20,
            )
            nom_response.raise_for_status()
            results = nom_response.json()
            if results:
                item = results[0]
                return {
                    "display_name": item.get("display_name", search_query),
                    "lat": float(item["lat"]),
                    "lon": float(item["lon"]),
                    "type": item.get("type", "place"),
                    "source": "Nominatim / OpenStreetMap",
                }
        except (requests.RequestException, ValueError, KeyError, TypeError):
            pass

    # Last-resort approximate anchors for the default Durgapur examples.
    # These coordinates match the named hubs in the user's original node list.
    local_aliases = {
        "sagarbhanga": {
            "display_name": "Sagarbhanga, Durgapur, Paschim Bardhaman, West Bengal, India (approximate hub)",
            "lat": 23.5290, "lon": 87.3510, "type": "local hub fallback",
            "source": "Built-in approximate Durgapur hub",
        },
        "city center": {
            "display_name": "City Center, Durgapur, Paschim Bardhaman, West Bengal, India (approximate hub)",
            "lat": 23.5450, "lon": 87.3450, "type": "local hub fallback",
            "source": "Built-in approximate Durgapur hub",
        },
    }
    key = normalized.lower()
    for alias, value in local_aliases.items():
        if alias in key:
            return value
    return None


def format_duration(seconds):
    minutes = max(0, int(round(seconds / 60)))
    hours, mins = divmod(minutes, 60)
    if hours:
        return f"{hours} hr {mins} min"
    return f"{mins} min"


def format_distance(metres):
    km = metres / 1000.0
    return f"{km:.2f} km"


def route_coordinates_to_latlon(route):
    # GeoJSON coordinate order is [longitude, latitude].
    return [(lat, lon) for lon, lat in route["geometry"]["coordinates"]]


@st.cache_data(ttl=60, show_spinner=False)
def request_osrm_routes(coordinates_key: tuple):
    """Get real driving routes from OSRM for origin, vias and destination."""
    coord_string = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in coordinates_key)
    url = f"{OSRM_ROUTE_URL}/{coord_string}"
    params = {
        "overview": "full",
        "geometries": "geojson",
        "steps": "true",
        "alternatives": "true",
        "continue_straight": "false",
        "annotations": "true",
    }
    response = requests.get(url, params=params, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    if payload.get("code") != "Ok" or not payload.get("routes"):
        raise ValueError(payload.get("message", "The routing service returned no route."))
    return payload


def maneuver_text(maneuver, road_name):
    kind = (maneuver or {}).get("type", "continue").replace("_", " ").title()
    modifier = (maneuver or {}).get("modifier", "")
    modifier = modifier.replace("_", " ").strip().title()
    road = road_name.strip() if road_name else "the road"

    if kind.lower() == "arrive":
        return "You have arrived at your destination."
    if kind.lower() == "depart":
        return f"Start and continue on {road}."
    if modifier:
        return f"{kind} {modifier} onto {road}."
    return f"{kind} on {road}."


def extract_steps(route):
    rows = []
    step_no = 1
    for leg_no, leg in enumerate(route.get("legs", []), start=1):
        for step in leg.get("steps", []):
            maneuver = step.get("maneuver", {})
            road_name = step.get("name") or step.get("ref") or "Unnamed road"
            rows.append(
                {
                    "Step": step_no,
                    "Leg": leg_no,
                    "Instruction": maneuver_text(maneuver, road_name),
                    "Road": road_name,
                    "Distance": format_distance(step.get("distance", 0)),
                    "Duration": format_duration(step.get("duration", 0)),
                }
            )
            step_no += 1
    return pd.DataFrame(rows)


def make_route_map(points, names, route_options, selected_index):
    center = points[0]
    fmap = folium.Map(
        location=center,
        zoom_start=12,
        control_scale=True,
        tiles="OpenStreetMap",
    )

    colors = ["#00d084", "#ffb020", "#40a9ff", "#c084fc", "#fb7185"]
    # Draw alternative routes first; selected route is drawn last and thicker.
    draw_order = [i for i in range(len(route_options)) if i != selected_index]
    draw_order.append(selected_index)

    for idx in draw_order:
        route = route_options[idx]
        coords = route_coordinates_to_latlon(route)
        is_selected = idx == selected_index
        folium.PolyLine(
            coords,
            color=colors[idx % len(colors)],
            weight=7 if is_selected else 4,
            opacity=0.95 if is_selected else 0.55,
            tooltip=(
                f"{'Selected route' if is_selected else f'Alternative {idx + 1}'}"
                f" • {format_distance(route['distance'])}"
                f" • {format_duration(route['duration'])}"
            ),
        ).add_to(fmap)

    for idx, point in enumerate(points):
        if idx == 0:
            color, label = "green", "START"
        elif idx == len(points) - 1:
            color, label = "red", "DESTINATION"
        else:
            color, label = "blue", f"VIA {idx}"
        folium.Marker(
            point,
            tooltip=f"{label}: {names[idx]}",
            popup=folium.Popup(names[idx], max_width=300),
            icon=folium.Icon(color=color, icon="map-marker", prefix="fa"),
        ).add_to(fmap)

    all_coords = []
    for route in route_options:
        all_coords.extend(route_coordinates_to_latlon(route))
    if all_coords:
        fmap.fit_bounds(all_coords, padding=(25, 25))
    return fmap


def create_gpx(route, route_name="Smart Route Finder route"):
    root = ET.Element(
        "gpx",
        attrib={
            "version": "1.1",
            "creator": "Smart Route Finder 10.0",
            "xmlns": "http://www.topografix.com/GPX/1/1",
        },
    )
    trk = ET.SubElement(root, "trk")
    ET.SubElement(trk, "name").text = route_name
    seg = ET.SubElement(trk, "trkseg")
    for lat, lon in route_coordinates_to_latlon(route):
        ET.SubElement(
            seg,
            "trkpt",
            attrib={"lat": f"{lat:.7f}", "lon": f"{lon:.7f}"},
        )
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def google_maps_link(points):
    if len(points) < 2:
        return ""
    origin = f"{points[0][0]},{points[0][1]}"
    destination = f"{points[-1][0]},{points[-1][1]}"
    params = (
        f"api=1&origin={quote(origin)}&destination={quote(destination)}"
        "&travelmode=driving"
    )
    if len(points) > 2:
        waypoints = "|".join(f"{lat},{lon}" for lat, lon in points[1:-1])
        params += f"&waypoints={quote(waypoints)}"
    return f"https://www.google.com/maps/dir/?{params}"


# --------------------------- SIDEBAR ---------------------------

with st.sidebar:
    st.header("⚙️ Route Configuration")
    st.caption("Search for places anywhere in India.")

    origin_text = st.text_input(
        "Origin",
        value="Sagarbhanga, Durgapur, West Bengal",
        help="Example: Sagarbhanga, Durgapur or 23.5290, 87.3510",
    )
    destination_text = st.text_input(
        "Destination",
        value="City Centre, Durgapur, West Bengal",
        help="Example: Kolkata Airport, West Bengal",
    )
    via_text = st.text_area(
        "Intermediate stops (optional)",
        placeholder="Enter one stop per line\nExample:\nBenachity, Durgapur\nPanagarh, West Bengal",
        height=100,
    )

    preference = st.selectbox(
        "Route preference",
        ["Fastest available", "Shortest among returned alternatives"],
        help=(
            "OSRM primarily optimizes driving time. The shortest option is selected "
            "only from the alternatives returned by the routing engine."
        ),
    )
    show_alternatives = st.checkbox("Show alternative routes", value=True)
    calculate = st.button("🚦 Calculate Real Road Route", type="primary", use_container_width=True)

    st.divider()
    st.subheader("Map information")
    st.caption("Map data: OpenStreetMap contributors")
    st.caption("Road routing: OSRM public demo server")
    st.caption("Geocoding: OpenStreetMap Nominatim")
    st.caption("Public endpoints are rate-limited and are not guaranteed uptime.")

# --------------------------- MAIN ROUTE WORKFLOW ---------------------------

if calculate:
    st.session_state.pop("last_route_result", None)
    raw_queries = [origin_text.strip()]
    via_queries = [x.strip() for x in via_text.splitlines() if x.strip()]
    raw_queries += via_queries + [destination_text.strip()]

    if not origin_text.strip() or not destination_text.strip():
        st.error("Please enter both an origin and a destination.")
    elif len(raw_queries) > 10:
        st.error("For this public demo, use no more than 8 intermediate stops.")
    else:
        resolved = []
        failed = []
        progress = st.progress(0, text="Finding your locations...")
        try:
            for idx, query in enumerate(raw_queries):
                place = geocode_place(query)
                if place is None:
                    failed.append(query)
                else:
                    resolved.append(place)
                progress.progress(
                    int((idx + 1) / len(raw_queries) * 100),
                    text=f"Searching: {query}",
                )
                # Nominatim asks clients to avoid rapid repeated requests.
                if idx < len(raw_queries) - 1:
                    time.sleep(1.05)

            progress.empty()
            if failed:
                st.error("Could not find these location(s): " + "; ".join(failed))
                st.info(
                    "Try a nearby landmark, add the district/state, or enter coordinates as "
                    "latitude, longitude. The app now tries Photon and Nominatim automatically."
                )
            elif len(resolved) >= 2:
                points = [(p["lat"], p["lon"]) for p in resolved]
                names = [p["display_name"] for p in resolved]
                key = tuple((round(lat, 6), round(lon, 6)) for lat, lon in points)

                with st.spinner("Calculating routes on the real road network..."):
                    payload = request_osrm_routes(key)

                routes = payload["routes"]
                if not show_alternatives:
                    routes = routes[:1]

                if preference == "Shortest among returned alternatives":
                    selected_index = min(
                        range(len(routes)), key=lambda i: routes[i]["distance"]
                    )
                else:
                    selected_index = min(
                        range(len(routes)), key=lambda i: routes[i]["duration"]
                    )

                st.session_state["last_route_result"] = {
                    "places": resolved,
                    "points": points,
                    "names": names,
                    "routes": routes,
                    "selected_index": selected_index,
                    "preference": preference,
                    "timestamp": datetime.now().strftime("%d-%m-%Y %I:%M:%S %p"),
                }
                st.rerun()
        except requests.exceptions.Timeout:
            st.error("The routing/geocoding service timed out. Please try again.")
        except requests.exceptions.RequestException as exc:
            st.error(f"Network/service error: {exc}")
            st.info("The free public service may be busy. Wait briefly and retry.")
        except ValueError as exc:
            st.error(str(exc))
        except Exception as exc:
            st.error(f"Unexpected error: {exc}")

# --------------------------- RESULTS ---------------------------

result = st.session_state.get("last_route_result")

if result:
    routes = result["routes"]
    selected_index = result["selected_index"]
    selected_route = routes[selected_index]
    distance_km = selected_route["distance"] / 1000
    duration_min = selected_route["duration"] / 60
    arrival_text = format_duration(selected_route["duration"])

    st.success("Real road-network route calculated successfully.")
    geocoder_sources = ", ".join(sorted({p.get("source", "Geocoder") for p in result["places"]}))
    st.caption(
        f"Calculated: {result['timestamp']} • Routing engine: OSRM • "
        f"Map/road data: OpenStreetMap • Location search: {geocoder_sources}"
    )
    if any("fallback" in p.get("type", "") for p in result["places"]):
        st.warning(
            "At least one Durgapur location used an approximate built-in hub coordinate "
            "because both online geocoders did not return a result. Verify the pin on the map."
        )

    metric_cols = st.columns(4)
    metric_cols[0].metric("Road distance", format_distance(selected_route["distance"]))
    metric_cols[1].metric("Estimated driving time", format_duration(selected_route["duration"]))
    metric_cols[2].metric("Route alternatives", str(len(routes)))
    metric_cols[3].metric("Stops", str(len(result["points"])))

    st.subheader("🗺️ Real road route map")
    fmap = make_route_map(
        result["points"], result["names"], routes, selected_index
    )
    st_folium(fmap, height=590, use_container_width=True, returned_objects=[])

    st.subheader("Route comparison")
    comparison_rows = []
    for idx, route in enumerate(routes):
        comparison_rows.append(
            {
                "Route": f"Route {idx + 1}" + (" (Selected)" if idx == selected_index else ""),
                "Distance (km)": round(route["distance"] / 1000, 2),
                "Estimated time": format_duration(route["duration"]),
                "Distance (m)": int(route["distance"]),
                "Duration (sec)": int(route["duration"]),
            }
        )
    comparison = pd.DataFrame(comparison_rows)
    st.dataframe(
        comparison[["Route", "Distance (km)", "Estimated time"]],
        use_container_width=True,
        hide_index=True,
    )

    st.subheader("📍 Journey locations")
    for idx, name in enumerate(result["names"]):
        if idx == 0:
            st.write(f"🟢 **START:** {name}")
        elif idx == len(result["names"]) - 1:
            st.write(f"🔴 **DESTINATION:** {name}")
        else:
            st.write(f"🔵 **STOP {idx}:** {name}")

    st.subheader("🧭 Turn-by-turn instructions")
    steps_df = extract_steps(selected_route)
    if not steps_df.empty:
        st.dataframe(steps_df, use_container_width=True, hide_index=True)
        csv_bytes = steps_df.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            "⬇️ Download turn-by-turn instructions (CSV)",
            data=csv_bytes,
            file_name="smart_route_directions.csv",
            mime="text/csv",
        )
    else:
        st.info("The routing engine did not return turn-by-turn steps for this journey.")

    gpx_bytes = create_gpx(selected_route, "Smart Route Finder 10.0")
    download_cols = st.columns(2)
    download_cols[0].download_button(
        "⬇️ Download route (GPX)",
        data=gpx_bytes,
        file_name="smart_route_finder_route.gpx",
        mime="application/gpx+xml",
        use_container_width=True,
    )
    maps_url = google_maps_link(result["points"])
    download_cols[1].link_button(
        "Open journey in Google Maps",
        url=maps_url,
        use_container_width=True,
    )

    with st.expander("Technical route data"):
        st.json(
            {
                "distance_metres": round(selected_route["distance"], 2),
                "duration_seconds": round(selected_route["duration"], 2),
                "legs": len(selected_route.get("legs", [])),
                "geometry_points": len(selected_route.get("geometry", {}).get("coordinates", [])),
                "engine": "OSRM",
                "road_data": "OpenStreetMap",
                "live_traffic": False,
            }
        )

else:
    st.info(
        "Enter an origin and destination in the sidebar, then select "
        "**Calculate Real Road Route**."
    )
    st.subheader("Try these example journeys")
    examples = pd.DataFrame(
        [
            ["Sagarbhanga, Durgapur", "City Centre, Durgapur"],
            ["Durgapur Railway Station", "Andal Airport, West Bengal"],
            ["Durgapur", "Kolkata, West Bengal"],
            ["Durgapur", "Siliguri, West Bengal"],
            ["Durgapur", "Howrah Railway Station, West Bengal"],
        ],
        columns=["Origin", "Destination"],
    )
    st.dataframe(examples, use_container_width=True, hide_index=True)

st.divider()
st.markdown(
    """
    **Data and accuracy notice**

    - Road geometry, route distance and baseline duration are calculated from the
      OpenStreetMap road network through OSRM.
    - This app does not receive Google's proprietary traffic data, live congestion,
      police reports, road closures or incident feed.
    - OSRM's duration is a routing estimate, not a guaranteed arrival time. Actual
      journey time depends on traffic, weather, signals, roadworks and driving.
    - Search results depend on OpenStreetMap coverage and place-name quality.
    - The public OSRM and Nominatim endpoints are community/demo services. For a
      high-traffic public product, deploy your own routing/geocoding backend or use
      a provider whose usage terms and capacity fit your app.
    """
)
st.caption("SMART ROUTE FINDER 10.0 • Built with Streamlit, OpenStreetMap, OSRM and Folium")
