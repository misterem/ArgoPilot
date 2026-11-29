// A stand-in for Open-Meteo, so the end-to-end test never touches the internet.
// weather-service is pointed here (PROVIDER_BASE_URL). Every forecast is 8 days starting yesterday (UTC,
// utc_offset_seconds 0), so whatever the date, weather-service finds today … today+6 in it.
import http from "node:http";

const PORT = Number(process.env.PORT ?? 18090);
const DAY_MS = 86_400_000;
const ET0_MM = [5.1, 5.4, 4.8, 5.6, 5.0, 4.6, 5.2, 5.3];
const RAIN_MM = [0, 0, 0, 1.2, 0, 0, 0, 0];

http
  .createServer((req, res) => {
    const url = new URL(req.url ?? "/", "http://fake");
    if (url.pathname === "/health") {
      res.writeHead(200).end("ok");
      return;
    }
    if (url.pathname !== "/v1/forecast") {
      res.writeHead(404).end();
      return;
    }
    const start = Date.now() - DAY_MS;
    const body = {
      latitude: Number(url.searchParams.get("latitude")),
      longitude: Number(url.searchParams.get("longitude")),
      utc_offset_seconds: 0,
      timezone: "GMT",
      daily_units: { time: "iso8601", et0_fao_evapotranspiration: "mm", precipitation_sum: "mm" },
      daily: {
        time: ET0_MM.map((_, i) => new Date(start + i * DAY_MS).toISOString().slice(0, 10)),
        et0_fao_evapotranspiration: ET0_MM,
        precipitation_sum: RAIN_MM,
      },
    };
    res.writeHead(200, { "Content-Type": "application/json" }).end(JSON.stringify(body));
  })
  .listen(PORT, "127.0.0.1");
