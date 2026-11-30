// Vercel serverless function: returns {india: summary, us: summary, forex: summary}
// read from the `data` branch of the GitHub repo. Public repo: no token needed.
// Private repo: set GITHUB_TOKEN (read-only, contents) in Vercel env vars.
const REPO = process.env.DATA_REPO || "tarunbakhultech/algo-trade";
const BRANCH = process.env.DATA_BRANCH || "data";
const MARKETS = ["india", "us", "forex"];

async function getOne(m) {
  const token = process.env.GITHUB_TOKEN;
  const url = token
    ? `https://api.github.com/repos/${REPO}/contents/${m}/summary.json?ref=${BRANCH}`
    : `https://raw.githubusercontent.com/${REPO}/${BRANCH}/${m}/summary.json?t=${Date.now()}`;
  const headers = token
    ? { Authorization: `Bearer ${token}`, Accept: "application/vnd.github.raw+json", "User-Agent": "algo-trade-dashboard" }
    : { "User-Agent": "algo-trade-dashboard" };
  const r = await fetch(url, { headers });
  if (!r.ok) return null;
  return r.json();
}

module.exports = async (req, res) => {
  const out = {};
  await Promise.all(MARKETS.map(async m => { try { out[m] = await getOne(m); } catch (e) { out[m] = null; } }));
  res.setHeader("Cache-Control", "s-maxage=60, stale-while-revalidate=300");
  res.setHeader("Content-Type", "application/json");
  res.status(200).send(JSON.stringify(out));
};
