// Last price of up to 3 open option contracts, for the once-a-second price on the dashboard.
// The Upstox Analytics Token (read-only) stays here on the server; the page only gets prices.
const KEY = /^(NSE_FO|BSE_FO)\|\d{1,12}$/;

module.exports = async (req, res) => {
  const keys = String((req.query || {}).keys || "").split(",").filter(Boolean);
  const token = (process.env.UPSTOX_ANALYTICS_TOKEN || "").trim();
  const no = (code, why) => { res.setHeader("Cache-Control", "no-store"); res.status(code).json({ ok: false, why }); };
  if (!keys.length || keys.length > 3 || !keys.every(k => KEY.test(k))) return no(400, "bad keys");
  if (!token) return no(200, "no token");
  try {
    const r = await fetch("https://api.upstox.com/v3/market-quote/ltp?instrument_key=" + encodeURIComponent(keys.join(",")),
      { headers: { Accept: "application/json", Authorization: "Bearer " + token }, signal: AbortSignal.timeout(4000) });
    if (!r.ok) return no(200, r.status === 401 ? "token refused" : "Upstox answered " + r.status);
    const px = {};
    for (const v of Object.values((await r.json()).data || {})) if (keys.includes(v.instrument_token) && v.last_price) px[v.instrument_token] = v.last_price;
    res.setHeader("Cache-Control", "public, max-age=0, s-maxage=1"); // many open pages still make one call a second
    res.status(200).json({ ok: true, at: new Date().toISOString(), px });
  } catch (e) { no(200, "Upstox did not answer"); }
};
