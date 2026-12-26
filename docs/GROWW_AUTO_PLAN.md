# Groww Auto Investor: plan

*26 Dec 2026. Sirf plan hai, abhi kuch build nahi hua. Jo cheez docs se pakki nahi hui, uske aage **[test]** likha hai.*

## 1. Seedha jawab

| Aapne maanga | Ho sakta hai? | Kaise |
|---|---|---|
| Khud stock dhoondhe, khareede, beche | Haan | Groww Trade API, delivery (CNC) order |
| Har stock ka SL aur target | Haan | SL Groww ke server par GTT order. Target bot khud dekhega, kyunki Groww ka OCO (SL + target ek saath) cash mein sirf intraday (MIS) ke liye hai |
| MTF | Lagbhag haan **[test]** | Groww ka FAQ aur SDK dono MTF bolte hain, par order docs ki product list mein sirf CNC, MIS, NRML hai. 1 share se test karenge |
| Pledge | Aadha | Pledge Groww app mein OTP se hota hai, API mein nahi. Pledge ke baad margin API mein `collateral_available` dikhta hai, bot use kar lega |
| IPO | Groww API se nahi | **Upstox ka IPO API** (Aug 2026, beta) apply kar deta hai. UPI mandate phone par aapko hi approve karna hoga |
| Auto Buy / Auto Sell toggle | Haan | Section 7 |
| News, company records, fundamentals | Haan, free | Upstox API + NSE filings |

**Kaam ka batwara: Groww = stocks ka paisa. Upstox = data + IPO.** Upstox aapke bot mein pehle se juda hai.

Poora paisa Upstox par kyun nahi: wahan MTF ka order docs mein pakka hai, par chhote paise par mehnga hai (delivery Rs 20 per order; MTF byaj Rs 20/din har Rs 40,000 par) aur token roz phone par approve karna padta hai. Groww par brokerage 0.1% (min Rs 5), byaj 14.95% saalana, aur TOTP se login apne aap. Agar Groww par MTF test fail hua, to sirf MTF wala hissa Upstox par jayega.

## 2. Pehle kisne banaya hai

Exactly aisa (Groww + auto pick + MTF + IPO + toggle) koi taiyar repo nahi mila. Hisse alag alag milte hain:

| Project | Kya hai | Hum kya lenge |
|---|---|---|
| [OpenAlgo](https://github.com/marketcalls/openalgo) (marketcalls, 3.2k stars, AGPL) | 39 brokers ka platform, Groww bhi | Groww order/error handling ka tareeka. Iska Groww adapter MTF ko mana karta hai. AGPL hai, code copy nahi |
| [TradingAgent](https://github.com/marketcalls/TradingAgent) (marketcalls, MIT) | Har order se pehle Approve/Reject card | OFF mode ka approval card, jisme numbers server se aate hain, AI se nahi |
| [TradingAgents](https://github.com/TauricResearch/TradingAgents) (Tauric, 127k stars, Apache) | AI team research karti hai | Role baantna: fundamental, news, chart, risk |
| [Athena](https://github.com/maahin-1/athena-the-fund-manager) (maahin-1, MIT) | NSE ka AI fund manager, filings se fundamentals | "Number code nikale, AI sirf samjhaye" wala rule, filings padhna |
| [PKScreener](https://github.com/pkjmesra/PKScreener) aur [Screeni-py](https://github.com/pranjal-joshi/Screeni-py) (MIT) | NSE breakout / VCP scanner | VCP, breakout, leader filter ki definitions |
| [Paper-Trading-Bot / nsebot](https://github.com/tanmaykaper/Paper-Trading-Bot) (tanmaykaper, MIT) | NSE momentum bot, public paper record | 12-1 momentum ranking, results ke baad wali entry |
| [ipo-radar](https://github.com/harshitkhandelwal208/ipo-radar) (MIT) | IPO subscription + GMP tracker | IPO data jodne ka tareeka |
| [NseIndiaApi](https://github.com/BennyThadikaran/NseIndiaApi) (GPL) | NSE ka unofficial data | Alag library ki tarah, code copy nahi |

**Inke apne results se jo seekha, wahi design ka base hai:**

* Screeni-py: fayda zyada tar **leader filter** (jo stock pehle se market se tez hai) se aaya, pattern se nahi. Pattern sirf entry ka time batayega.
* Athena: AI analysts ka andaza simple baseline se behtar nahi nikla. Isliye AI akela stock nahi chunega; wo score ka ek hissa hai aur buri khabar par rok sakta hai.
* nsebot: chhote time ke trades charges kha gaye, 12-1 momentum hi bacha. Wo bhi 5 Oct se 24 Dec 2026 tak -8.87% par hai.
* NSE ka [Nifty200 Momentum 30](https://www.niftyindices.com/docs/default-source/indices/nifty200-momentum-30/momentum-strategy-whitepaper_2026.pdf): 2005 se 19.19% saalana, Nifty 200 ka 15.08%. 2008 mein -67.7% tak gira.
* Hamari apni study: 20 stocks ke intraday setups fail hue. Isliye ye system **hafton se mahino ka holding** karega, intraday nahi.

## 3. Data kahan se

| Data | Source | Kharcha |
|---|---|---|
| Live price, candles | Upstox (juda hua hai) | 0 |
| P&L, balance sheet, cash flow, ROE, ROCE, P/E vs sector, promoter/FII/DII, dividend | [Upstox Fundamentals API](https://upstox.com/developer/api-documentation/announcements/company-fundamentals-api) (May 2026) | 0; token par chalna **[test]** |
| Stock ki news | [Upstox News API](https://upstox.com/developer/api-documentation/announcements/news-api) + Google News (hai) | 0 |
| Results, announcements, insider trading, pledge, shareholding | [NSE ke RSS feeds](https://www.nseindia.in/static/rss-feed) | 0; GitHub ke server se khulna **[test]** |
| IPO list, price band, dates, subscription | Upstox IPO API | 0 |
| GMP | Public tracker sites, unofficial number | 0 |
| Balance, holdings, orders | Groww API | Section 8 |

## 4. Stock kaise chunega

**Roz shaam (market band hone ke baad), 4 step:**

1. **Kachra bahar:** roz ka turnover Rs 2 crore se kam, ASM/GSM list, promoter pledge 20% se upar, baar baar circuit, auditor resign ya fraud ki khabar.
2. **Score (100):**

| Hissa | Points | Kya dekhega |
|---|---|---|
| Taakat (momentum) | 30 | 6 aur 12 mahine ka return, volatility ke hisaab se, Nifty se tulna |
| Company (fundamental) | 30 | Sales/profit growth, ROCE, karz, cash flow, promoter/FII badh rahe ya nahi |
| Chart | 20 | 200-DMA ke upar, VCP, 50-din breakout, pullback, volume |
| News aur filings | 20 | Naya order, results, upgrade. AI padhega, source ke saath |

3. **AI check:** top 10 par bull vs bear bahas. AI ka har number data se match hona chahiye. AI trade rok sakta hai ya score ghata sakta hai.
4. **Final list:** top 3-5, har ek ke saath entry, SL, target aur 3 line ki wajah.

**Chaar tarah ke mauke:**

| Naam | Kab | SL / target ki shuruaat |
|---|---|---|
| **Leader** | Score upar, breakout ya pullback | 2.5 ATR (6-12%) / 2.5x risk, phir trailing |
| **Dip** ("HDFC gir raha hai") | Badi, mazboot company 52-hafte ke high se 10%+ niche, profit theek, girne ki wajah company ki kharabi nahi, aur price ne palatna shuru kiya | Naye low ke niche / purane high ka 60% wapas |
| **Penny / small** | Rs 100 se niche, market cap Rs 500 crore+, karz kam, profit badh raha, volume 2x | 10-15% / 3x risk. MTF nahi, sirf cash |
| **Dividend** | Yield 4%+, 5 saal se lagatar, dividend cash flow se aa raha | 12% / lamba hold |

Ye saare number **shuruaati** hain; backtest inhe badlega.

**Bechega kab:** SL laga, target/trailing laga, score 40 se niche, badi buri khabar, 60 din mein kuch nahi hua, ya bahut behtar stock mila (fark charges se 3 guna ho tabhi).

## 5. Paisa kaise lagega (100% use)

Charges chhote paise par matter karte hain. Groww delivery, khareed + bech ka kul kharcha (brokerage, STT, DP, stamp, GST):

| Ek stock mein | Kul kharcha | % |
|---|---|---|
| Rs 5,000 | Rs 46 | 0.93% |
| Rs 10,000 | Rs 69 | 0.69% |
| Rs 20,000 | Rs 115 | 0.58% |

Isliye Rs 20,000 par **3 stock**, phir har extra Rs 10,000 par ek aur, max 8.

* **Baantna:** score zyada = hissa zyada; jhatke wala stock = hissa kam. Ek stock max 45%, penny kul max 20%, ek sector max 2 stock.
* **100% use:** sirf charges ke liye 1-2% cash. Paisa khali hua to agle din next best stock mein.
* **MTF dial dashboard par: 1x, 2x, 3x, 4x** (4x Groww ki max limit, stock ke hisaab se kam ho sakti hai). Plan mein default 2x:

| Dial | Rs 20,000 se kharid | Byaj 30 din | Stock 10% gire to aapke paise par |
|---|---|---|---|
| 1x | Rs 20,000 | 0 | -10% |
| 2x | Rs 40,000 | Rs 246 | -20% |
| 3x | Rs 60,000 | Rs 492 | -30% |
| 4x | Rs 80,000 | Rs 737 | -40% |

  MTF par brokerage 0.1% aur pledge/unpledge Rs 20 + GST har baar, alag se. Margin kam padne lage to bot sabse kamzor stock khud bechega, warna Groww Rs 50 lekar apni marzi se bechta hai.
* **Pledge:** CNC mein pade stocks aap app mein pledge karoge (Rs 20 + GST, OTP). Naya margin dikhte hi bot use MTF mein laga dega. Bot tabhi bolega jab fayda charges se zyada ho.
* **Har mahine Rs 5-10k:** bot balance badhta dekhega aur poora paisa **ek hi** best stock mein dalega (nayi entry ya jo chal raha hai usme), taaki charges na katein.

## 6. IPO

1. Upstox se open IPO roz check.
2. Score: subscription (QIB, total), GMP, fresh issue ya OFS, company ka profit, valuation.
3. **Shuruaati rule:** GMP 15%+ **aur** kul subscription 30x+. [300+ IPO ki ek study](https://dev-ritik.github.io/blog/2025/12/31/i-analyzed-300-indian-ipos-heres-what-actually-works) mein GMP 15-20% wale 85% baar upar list hue, 30-50x wale 81% baar; 10x se kam wale 43% ya kam.
4. Aakhri din dopahar mein faisla, kyunki asli subscription tabhi dikhta hai. Bot apply karega, **aap phone par UPI mandate approve karoge** (Auto ON mein bhi, ye UPI ka rule hai).
5. Allot hua to listing ke din bechna default. Usi study mein listing ke baad hold karne ka koi bharosemand signal nahi mila.

Dhyan ki baat: IPO ka paisa **bank account** mein block hota hai, Groww mein nahi. Retail ka ek lot aam taur par Rs 10-15 hazaar. To jis mahine achha IPO ho, bot kahega ki us mahine ka top-up bank mein hi rakho. Allot hue shares Upstox demat mein aayenge aur wahin se bikenge.

## 7. Dashboard: "Auto" toggle

Do alag switch: **Auto Buy** aur **Auto Sell**.

| | ON | OFF |
|---|---|---|
| Khareed | Seedha order, baad mein khabar | Card: stock, wajah, paisa, SL, target, [Approve] [Reject] |
| Bech | Target, trailing, buri khabar par khud bechega | Pehle poochega |
| **Stop loss** | Khud lagega | **Tab bhi khud lagega.** Khareed approve karte hi SL Groww par lag jata hai, warna aap busy ho to SL kaam nahi karega |

* Approve dabane par bot price dobara dekhega. 1% se zyada bhaag gaya to naya card. Card usi din ke market close par expire.
* "Good news" card bhi yahin: *"HDFC Bank 12% niche, profit theek hai, palat raha hai. Rs 7,000 lagayein?"* Paisa kam ho to likha hoga kitna add karna hai.
* Ek **STOP** button: naye order band.

**Approve button kaise surakshit rahega:** dashboard aur repo dono public hain. Isliye asli holdings, approval aur toggle ek nayi **private** repo (`algo-control`) mein rahenge. Aapke phone mein sirf usi repo ka token hoga. Bina token wale ko na holdings dikhengi, na button chalega. Vercel par koi key nahi. Phone par alert ke liye Telegram wapas on kar sakte hain (code history mein hai).

## 8. System

```
Shaam (GitHub Actions)              Market time (har minute)
data -> filter -> score -> AI       toggle + approvals padho
     -> top list + plan        ->   Groww order (static IP se) -> fill check -> SL GTT
                                    holdings / news / margin dekho -> bech ya trail
                                    private repo -> dashboard
```

**Naye parts:** `brokers/groww.py`, `brokers/paper.py`, `invest/universe.py`, `fundamentals.py`, `score.py`, `allocate.py`, `ipo.py`, `approve.py`, `run.py`.
**Purane jo dobara kaam aayenge:** `core/news.py`, `core/claude_brain.py` (Gemini/Claude), `core/indicators.py`, `core/health.py`, `core/lease.py`, dashboard.
Options wala paper bot waise hi chalta rahega; dono ka paisa aur record alag.

**Order ki suraksha:** har order ka apna reference id (do baar na lage), bhejne ke baad Groww se confirm, bot restart ho to pehle Groww ki holdings se milaan, limit order (market order nahi).

**Kharcha:**

| Cheez | Kitna | Zaroori? |
|---|---|---|
| Static IP | ~Rs 200/mahina ([example](https://www.trueip.in/brokers/groww-trade-api-static-ip/)) | **Haan.** April 2026 se SEBI rule: API order sirf registered IP se. GitHub ka IP badalta rehta hai, to order ek fixed-IP proxy se jayenge |
| Groww API | Free plan mein order, holdings, margin hain; live data nahi (wo Upstox se free) **[test]** | Free kaafi na ho to Rs 499 + GST = Rs 589/mahina |
| Groww DDPI | Rs 100 + GST, ek baar | **Haan.** Iske bina har bech par CDSL ka TPIN/OTP |
| AI | Gemini free | Nahi |

Rs 20,000 par Rs 589/mahina matlab ~2.9% har mahine, isliye pehle free plan.
Apne khud ke account ke liye 10 order/second se kam par algo registration nahi chahiye.

## 9. Kaam ka order

1. **Research:** scoring ka backtest poore charges ke saath, Nifty 200 Momentum 30 se tulna. Band ho chuki companies ka data na hone se result thoda achha dikhega; ye report mein likha hoga.
2. **Paper:** wahi code, nakli paisa, naya "Invest" tab. Toggle aur approval cards yahin test.
3. **Groww jodna:** asli 1-1 share se test: CNC, GTT SL, MTF, bech.
4. **Asli paisa, OFF mode:** har order aapke approve se.
5. **ON:** jab aap switch dabao.
6. **IPO module:** step 2 ke saath list aur score, step 4 ke saath apply.

**Aapko karna hoga (step 3 se pehle):** Groww par API key + TOTP banana, DDPI on karna, static IP lena, keys GitHub Secrets mein daalna (chat mein nahi). `config/keys.json` public hai, isliye Groww ki key wahan kabhi nahi jayegi.

## 10. Sources

Groww: [SDK docs](https://groww.in/trade-api/docs/python-sdk), [product list](https://groww.in/trade-api/docs/python-sdk/annexures), [smart orders](https://groww.in/trade-api/docs/curl/smart-orders), [margin](https://groww.in/trade-api/docs/python-sdk/margin), [Trade API FAQ](https://groww.in/trade-api), [API plans](https://groww.in/blog/api-trading-on-groww), [charges](https://groww.in/pricing/stocks), [MTF](https://groww.in/stocks/mtf), [pledge](https://groww.in/blog/pledge-margin), [DDPI](https://groww.in/blog/what-is-demat-debit-and-pledge-instruction), [static IP](https://groww.in/blog/static-ip-api-trading-setup). MTF constant: `growwapi` 1.5.0 ka `PRODUCT_MTF`.
Upstox: [Apply IPO](https://upstox.com/developer/api-documentation/apply-ipo/), [MTF](https://upstox.com/developer/api-documentation/announcements/mtf-support), [charges](https://upstox.com/brokerage-charges/), [token flow](https://upstox.com/developer/api-documentation/announcements/access-token-flow).
Rules: [Zerodha: SEBI algo rules](https://zerodha.com/z-connect/business-updates/explaining-the-latest-sebi-algo-trading-regulations), [Upstox: April 2026 changes](https://community.upstox.com/t/important-new-sebi-exchange-mandates-for-api-trading-effective-1st-april-2026/14822).
