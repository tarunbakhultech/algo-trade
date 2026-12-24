// Saves an AI key from the dashboard as an encrypted GitHub Actions secret and
// starts a fresh bot run that uses it. The key passes through memory only: it is
// never logged, stored here, or sent back. GitHub secrets cannot be read back.
//
// Vercel environment variables (Settings > Environment Variables):
//   DASH_PASSWORD         your own password, 12+ characters
//   GITHUB_SECRETS_TOKEN  fine-grained token for this one repo: Secrets read/write, Actions read/write
const crypto = require("crypto");

const REPO = process.env.DATA_REPO || "tarunbakhultech/algo-trade";
const KINDS = {
  claude: {
    secret: "ANTHROPIC_API_KEY", shape: /^sk-ant-[\w-]{20,300}$/,
    test: k => fetch("https://api.anthropic.com/v1/models?limit=1", { headers: { "x-api-key": k, "anthropic-version": "2023-06-01" } }),
  },
  gemini: {
    secret: "GEMINI_API_KEY", shape: /^[\w.-]{20,300}$/,
    test: k => fetch("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", { headers: { "x-goog-api-key": k } }),
  },
};
const fails = new Map(); // address -> [count, first time]; a brake on guessing, per warm instance

const ready = () => (process.env.DASH_PASSWORD || "").length >= 12 && !!process.env.GITHUB_SECRETS_TOKEN;
const sha = s => crypto.createHash("sha256").update(String(s)).digest();
const same = (a, b) => crypto.timingSafeEqual(sha(a), sha(b));

function gh(method, path, body) {
  return fetch(`https://api.github.com/repos/${REPO}${path}`, {
    method,
    headers: { Authorization: `Bearer ${process.env.GITHUB_SECRETS_TOKEN}`, Accept: "application/vnd.github+json", "User-Agent": "algo-trade-dashboard" },
    body: body ? JSON.stringify(body) : undefined,
  });
}

async function seal(value, publicKey) {
  const sodium = require("libsodium-wrappers");
  await sodium.ready;
  const box = sodium.crypto_box_seal(sodium.from_string(value), sodium.from_base64(publicKey, sodium.base64_variants.ORIGINAL));
  return sodium.to_base64(box, sodium.base64_variants.ORIGINAL);
}

module.exports = async (req, res) => {
  const say = (code, body) => { res.statusCode = code; res.setHeader("Content-Type", "application/json"); res.setHeader("Cache-Control", "no-store"); res.end(JSON.stringify(body)); };
  try {
    if (req.method === "GET") return say(200, { ready: ready() });
    if (req.method !== "POST") return say(405, { error: "method" });
    if (!ready()) return say(503, { error: "setup" });
    // only our own page may post here
    let from = "";
    try { from = new URL(req.headers.origin || "").host; } catch (e) { /* no origin */ }
    if (!from || from !== req.headers.host) return say(403, { error: "origin" });
    const who = String(req.headers["x-forwarded-for"] || "").split(",")[0].trim();
    const f = fails.get(who);
    if (f && f[0] >= 5 && Date.now() - f[1] < 15 * 60000) return say(429, { error: "wait" });

    const b = req.body && typeof req.body === "object" ? req.body : {};
    if (!same(b.password || "", process.env.DASH_PASSWORD)) {
      fails.set(who, f && Date.now() - f[1] < 15 * 60000 ? [f[0] + 1, f[1]] : [1, Date.now()]);
      await new Promise(r => setTimeout(r, 800));
      return say(401, { error: "password" });
    }
    fails.delete(who);
    const kind = Object.prototype.hasOwnProperty.call(KINDS, b.provider) ? KINDS[b.provider] : null;
    if (!kind) return say(400, { error: "provider" });

    if (b.remove === true) {
      const d = await gh("DELETE", `/actions/secrets/${kind.secret}`);
      if (!d.ok && d.status !== 404) return say(502, { error: "github" });
    } else {
      const key = String(b.key || "").trim();
      if (!kind.shape.test(key)) return say(400, { error: "shape" });
      const t = await kind.test(key);
      if ([400, 401, 403].includes(t.status)) return say(400, { error: "rejected" });
      if (!t.ok && t.status !== 429) return say(502, { error: "provider_down" });
      const pk = await gh("GET", "/actions/secrets/public-key");
      if (!pk.ok) return say(502, { error: "github" });
      const { key: pub, key_id } = await pk.json();
      const p = await gh("PUT", `/actions/secrets/${kind.secret}`, { encrypted_value: await seal(key, pub), key_id });
      if (!p.ok) return say(502, { error: "github" });
    }
    // the running bot notices this waiting run and hands over within about 5 minutes
    const run = await gh("POST", "/actions/workflows/india.yml/dispatches", { ref: "main" });
    return say(200, { ok: true, restarted: run.ok });
  } catch (e) {
    return say(500, { error: "server" }); // no details: an error text could contain the request
  }
};
