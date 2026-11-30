"use client";

import "leaflet/dist/leaflet.css";
import { createComponentImplementation } from "@a2ui/react";
import {
	DomEvent,
	type LatLng,
	type LatLngTuple,
	latLng,
	latLngBounds,
} from "leaflet";
import { useEffect } from "react";
import {
	CircleMarker,
	MapContainer,
	Popup,
	TileLayer,
	useMap,
	useMapEvents,
} from "react-leaflet";
import { clicked, MapApi, type Marker, markers } from "@/lib/app";

const WORLD: LatLngTuple = [20, 0];
const STREET = 13;
const SIZE = { height: 320, width: "100%" };
// Leaflet's panes and controls carry z-indexes up to 1000, above the chat's dialogs.
// A Row or a centred Column sizes its children to their content, and Leaflet's has none.
const WRAPPER = {
	isolation: "isolate",
	width: "100%",
	minWidth: 280,
	flexGrow: 1,
} as const;

/** Fits the view to the markers whenever they move: the world for none, the street around one, all of several. */
function View({ places }: { places: Marker[] }) {
	const map = useMap();
	const at = JSON.stringify(places.map(({ lat, lng }) => [lat, lng]));
	useEffect(() => {
		const points: LatLngTuple[] = JSON.parse(at);
		if (points.length === 0) map.fitWorld();
		else if (points.length === 1) map.setView(points[0], STREET);
		else map.fitBounds(latLngBounds(points), { padding: [24, 24] });
	}, [map, at]);
	return null;
}

/** A click's place as written, a longitude from another copy of the world brought into range. */
export function clickedAt({ lat, lng }: { lat: number; lng: number }) {
	// Leaflet's wrap() shifts a longitude already in range by its modulo arithmetic.
	const place = Math.abs(lng) > 180 ? latLng(lat, lng).wrap() : { lat, lng };
	return clicked(place.lat, place.lng);
}

/** Sends a click on the map, its place rounded as a click is written. */
function Clicks({ pick }: { pick: (at: Record<string, number>) => void }) {
	useMapEvents({
		click: ({ latlng }: { latlng: LatLng }) => pick(clickedAt(latlng)),
	});
	return null;
}

/** The Map in the preview: a marker per place in the list `data` is bound to, and each click written to `value` and sent. */
export const PlacesMap = createComponentImplementation(MapApi, ({ props }) => {
	const places = markers(props.data);
	const pick =
		props.action === undefined
			? undefined
			: async (at: Record<string, number>) => {
					props.setValue?.(at);
					await props.action?.();
				};
	return (
		<div style={WRAPPER}>
			<MapContainer center={WORLD} zoom={1} style={SIZE}>
				<TileLayer
					url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
					attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
				/>
				<View places={places} />
				{pick && <Clicks pick={pick} />}
				{places.map(({ index, lat, lng, label }) => (
					<CircleMarker
						key={index}
						center={[lat, lng]}
						radius={8}
						eventHandlers={{
							click: (event) => {
								DomEvent.stopPropagation(event);
								pick?.({ lat, lng, index });
							},
						}}
					>
						{label !== undefined && <Popup>{label}</Popup>}
					</CircleMarker>
				))}
			</MapContainer>
		</div>
	);
});
