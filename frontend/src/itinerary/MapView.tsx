import L from "leaflet";
import { useEffect, useMemo } from "react";
import { MapContainer, Marker, Polyline, Popup, TileLayer, useMap } from "react-leaflet";
import type { LodgingMarker, Marker as MarkerData } from "./schedule";

function numberedIcon(order: number): L.DivIcon {
  return L.divIcon({
    className: "map-pin",
    html: `<span>${order}</span>`,
    iconSize: [28, 28],
    iconAnchor: [14, 14],
    popupAnchor: [0, -14],
  });
}

function bedIcon(): L.DivIcon {
  return L.divIcon({
    className: "map-pin lodging-pin",
    html: `<span aria-hidden="true">🛏</span>`,
    iconSize: [28, 28],
    iconAnchor: [14, 14],
    popupAnchor: [0, -14],
  });
}

function FitToMarkers({ points }: { points: { lat: number; lng: number }[] }) {
  const map = useMap();
  useEffect(() => {
    if (points.length === 0) return;
    if (points.length === 1) {
      map.setView([points[0].lat, points[0].lng], 14);
      return;
    }
    map.fitBounds(
      points.map((m) => [m.lat, m.lng] as [number, number]),
      { padding: [30, 30], maxZoom: 15 },
    );
  }, [map, points]);
  return null;
}

const NO_LODGING: LodgingMarker[] = [];

export function MapView({ markers, lodging = NO_LODGING }: { markers: MarkerData[]; lodging?: LodgingMarker[] }) {
  const first = markers[0] ?? lodging[0];
  const center: [number, number] = first ? [first.lat, first.lng] : [20, 0];
  const path = markers.map((m) => [m.lat, m.lng] as [number, number]);
  const points = useMemo(() => [...markers, ...lodging], [markers, lodging]);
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
        {lodging.map((l) => (
          <Marker key={`lodging-${l.id}`} position={[l.lat, l.lng]} icon={bedIcon()}>
            <Popup>{`Lodging: ${l.label}`}</Popup>
          </Marker>
        ))}
        {path.length > 1 && <Polyline positions={path} />}
        <FitToMarkers points={points} />
      </MapContainer>
    </div>
  );
}
