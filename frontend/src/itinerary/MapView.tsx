import L from "leaflet";
import { useEffect } from "react";
import { MapContainer, Marker, Polyline, Popup, TileLayer, useMap } from "react-leaflet";
import type { Marker as MarkerData } from "./schedule";

function numberedIcon(order: number): L.DivIcon {
  return L.divIcon({
    className: "map-pin",
    html: `<span>${order}</span>`,
    iconSize: [28, 28],
    iconAnchor: [14, 14],
    popupAnchor: [0, -14],
  });
}

function FitToMarkers({ markers }: { markers: MarkerData[] }) {
  const map = useMap();
  useEffect(() => {
    if (markers.length === 0) return;
    if (markers.length === 1) {
      map.setView([markers[0].lat, markers[0].lng], 14);
      return;
    }
    map.fitBounds(
      markers.map((m) => [m.lat, m.lng] as [number, number]),
      { padding: [30, 30], maxZoom: 15 },
    );
  }, [map, markers]);
  return null;
}

export function MapView({ markers }: { markers: MarkerData[] }) {
  const first = markers[0];
  const center: [number, number] = first ? [first.lat, first.lng] : [20, 0];
  const path = markers.map((m) => [m.lat, m.lng] as [number, number]);
  return (
    <div className="map-view">
      <MapContainer center={center} zoom={first ? 13 : 2} scrollWheelZoom style={{ height: "100%", width: "100%" }}>
        <TileLayer
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
          url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
        />
        {markers.map((m) => (
          <Marker key={m.id} position={[m.lat, m.lng]} icon={numberedIcon(m.order)}>
            <Popup>{`${m.order}. ${m.label}`}</Popup>
          </Marker>
        ))}
        {path.length > 1 && <Polyline positions={path} />}
        <FitToMarkers markers={markers} />
      </MapContainer>
    </div>
  );
}
