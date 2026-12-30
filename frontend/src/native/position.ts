import { isNative } from "./platform";

/** One position, on request. There is no background tracking anywhere in the application. */
export async function currentPosition(): Promise<{ latitude: string; longitude: string }> {
  const options = { enableHighAccuracy: true, timeout: 15_000, maximumAge: 60_000 };
  const { coords } = isNative
    ? await (await import("@capacitor/geolocation")).Geolocation.getCurrentPosition(options)
    : await new Promise<GeolocationPosition>((done, fail) => navigator.geolocation.getCurrentPosition(done, fail, options));
  return { latitude: coords.latitude.toFixed(5), longitude: coords.longitude.toFixed(5) };
}
