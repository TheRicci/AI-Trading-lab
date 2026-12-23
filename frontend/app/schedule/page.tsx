"use client";

import { motion } from "framer-motion";
import { botColorFor } from "@/lib/types";

// ── Types ────────────────────────────────────────────────────────────────────

type Cloud = "aws" | "azure";
type Session = "open" | "mid" | "close" | "scraper";

interface BotSession {
  session: "open" | "mid" | "close";
  /** UTC time, e.g. "15:20" */
  utcTime: string;
  /** ET time, e.g. "11:20 AM" */
  etTime: string;
}

interface BotDef {
  id: string;
  displayName: string;
  strategy: string;
  strategyGroup: string;
  model: string;
  provider: string;
  cloud: Cloud;
  sessions: BotSession[];
  offsetMinutes?: number;
  offsetReason?: string;
  color: string;
}

interface ScraperDef {
  id: string;
  displayName: string;
  cloud: Cloud;
  session: "scraper";
  utcTimes: string[];
  etTimes: string[];
  color: string;
  description: string;
}

// ── DST-aware America/New_York -> UTC helpers ─────────────────────────────────

function currentNyUtcOffset(): number {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    timeZoneName: "short",
  }).formatToParts(new Date());
  const tz = parts.find((p) => p.type === "timeZoneName")?.value;
  return tz === "EDT" ? 4 : 5;
}

const NY_UTC_OFFSET = currentNyUtcOffset();

function etToUtc(etHour: number, etMin = 0): string {
  const h = (etHour + NY_UTC_OFFSET) % 24;
  return `${String(h).padStart(2, "0")}:${String(etMin).padStart(2, "0")}`;
}

// ── Bot registry ─────────────────────────────────────────────────────────────

const BOTS: BotDef[] = [
  // ── Azure bots ───────────────────────────────────────────────────────────
  {
    id: "open_gemini",
    displayName: "Open Gemini",
    strategy: "General",
    strategyGroup: "Open",
    model: "Gemini 3.8 Flash",
    provider: "Google Gemini",
    cloud: "azure",
    sessions: [{ session: "open", utcTime: etToUtc(10, 0), etTime: "10:00 AM" }],
    color: botColorFor("open_gemini"),
  },
  {
    id: "open_gptoss",
    displayName: "Open GPT-OSS",
    strategy: "General",
    strategyGroup: "Open",
    model: "GPT-OSS 120B",
    provider: "Groq + Tavily",
    cloud: "azure",
    sessions: [{ session: "open", utcTime: etToUtc(10, 0), etTime: "10:00 AM" }],
    color: botColorFor("open_gptoss"),
  },
  {
    id: "open_qwen",
    displayName: "Open Qwen",
    strategy: "General",
    strategyGroup: "Open",
    model: "Qwen 3.8 27B",
    provider: "Groq + Tavily",
    cloud: "azure",
    sessions: [{ session: "open", utcTime: etToUtc(10, 0), etTime: "10:00 AM" }],
    color: botColorFor("open_qwen"),
  },
  {
    id: "close_gemini",
    displayName: "Close Gemini",
    strategy: "Catalyst Drift",
    strategyGroup: "Close",
    model: "Gemini 3.8 Flash",
    provider: "Google Gemini",
    cloud: "azure",
    sessions: [{ session: "close", utcTime: etToUtc(15, 30), etTime: "3:30 PM" }],
    color: botColorFor("close_gemini"),
  },
  {
    id: "close_gptoss",
    displayName: "Close GPT-OSS",
    strategy: "Macro Rotation",
    strategyGroup: "Close",
    model: "GPT-OSS 120B",
    provider: "Groq + Tavily",
    cloud: "azure",
    sessions: [{ session: "close", utcTime: etToUtc(15, 30), etTime: "3:30 PM" }],
    color: botColorFor("close_gptoss"),
  },
  {
    id: "close_qwen",
    displayName: "Close Qwen",
    strategy: "Panic Reversal",
    strategyGroup: "Close",
    model: "Qwen 3.8 27B",
    provider: "Groq + Tavily",
    cloud: "azure",
    sessions: [{ session: "close", utcTime: etToUtc(15, 30), etTime: "3:30 PM" }],
    color: botColorFor("close_qwen"),
  },
  // ── AWS bots (America/New_York: open @ 10:10+ AM ET & close @ 3:36+ PM ET) ─
  {
    id: "fed_gemini",
    displayName: "Fed Gemini",
    strategy: "Fed Sentiment",
    strategyGroup: "Fed",
    model: "Gemini 3.8 Flash",
    provider: "Google Gemini",
    cloud: "aws",
    sessions: [
      { session: "open", utcTime: etToUtc(10, 10), etTime: "10:10 AM" },
      { session: "close", utcTime: etToUtc(15, 36), etTime: "3:36 PM" },
    ],
    offsetMinutes: 0,
    color: botColorFor("fed_gemini"),
  },
  {
    id: "fed_gptoss",
    displayName: "Fed GPT-OSS",
    strategy: "Fed Sentiment",
    strategyGroup: "Fed",
    model: "GPT-OSS 120B",
    provider: "Groq + Tavily",
    cloud: "aws",
    sessions: [
      { session: "open", utcTime: etToUtc(10, 10), etTime: "10:10 AM" },
      { session: "close", utcTime: etToUtc(15, 36), etTime: "3:36 PM" },
    ],
    offsetMinutes: 0,
    color: botColorFor("fed_gptoss"),
  },
  {
    id: "flow_gemini",
    displayName: "Flow Gemini",
    strategy: "Options Flow",
    strategyGroup: "Flow",
    model: "Gemini 3.8 Flash",
    provider: "Google Gemini",
    cloud: "aws",
    sessions: [
      { session: "open", utcTime: etToUtc(10, 16), etTime: "10:16 AM" },
      { session: "close", utcTime: etToUtc(15, 42), etTime: "3:42 PM" },
    ],
    offsetMinutes: 6,
    offsetReason: "Gemini quota stagger",
    color: botColorFor("flow_gemini"),
  },
  {
    id: "flow_qwen",
    displayName: "Flow Qwen",
    strategy: "Options Flow",
    strategyGroup: "Flow",
    model: "Qwen 3.8 27B",
    provider: "Groq + Tavily",
    cloud: "aws",
    sessions: [
      { session: "open", utcTime: etToUtc(10, 10), etTime: "10:10 AM" },
      { session: "close", utcTime: etToUtc(15, 36), etTime: "3:36 PM" },
    ],
    offsetMinutes: 0,
    color: botColorFor("flow_qwen"),
  },
  {
    id: "flow_short_gptoss",
    displayName: "Short-DTE GPT-OSS",
    strategy: "Short-DTE Flow (0-7d)",
    strategyGroup: "Flow",
    model: "GPT-OSS 120B",
    provider: "Groq + Tavily",
    cloud: "aws",
    sessions: [
      { session: "open", utcTime: etToUtc(10, 12), etTime: "10:12 AM" },
      { session: "mid", utcTime: etToUtc(12, 48), etTime: "12:48 PM" },
      { session: "close", utcTime: etToUtc(15, 48), etTime: "3:48 PM" },
    ],
    offsetReason: "3×/day after flow scrapes (10:12 / 12:48 / 15:48 ET)",
    color: botColorFor("flow_short_gptoss"),
  },
  {
    id: "conf_gemini",
    displayName: "Conf Gemini",
    strategy: "Confluence",
    strategyGroup: "Conf",
    model: "Gemini 3.8 Flash",
    provider: "Google Gemini",
    cloud: "aws",
    sessions: [
      { session: "open", utcTime: etToUtc(10, 22), etTime: "10:22 AM" },
      { session: "close", utcTime: etToUtc(15, 48), etTime: "3:48 PM" },
    ],
    offsetMinutes: 12,
    offsetReason: "Gemini quota stagger",
    color: botColorFor("conf_gemini"),
  },
  {
    id: "conf_gptoss",
    displayName: "Conf GPT-OSS",
    strategy: "Confluence",
    strategyGroup: "Conf",
    model: "GPT-OSS 120B",
    provider: "Groq + Tavily",
    cloud: "aws",
    sessions: [
      { session: "open", utcTime: etToUtc(10, 12), etTime: "10:12 AM" },
      { session: "close", utcTime: etToUtc(15, 38), etTime: "3:38 PM" },
    ],
    offsetMinutes: 2,
    offsetReason: "Groq GPT-OSS stagger (2m)",
    color: botColorFor("conf_gptoss"),
  },
  {
    id: "conf_qwen",
    displayName: "Conf Qwen",
    strategy: "Confluence",
    strategyGroup: "Conf",
    model: "Qwen 3.8 27B",
    provider: "Groq + Tavily",
    cloud: "aws",
    sessions: [
      { session: "open", utcTime: etToUtc(10, 16), etTime: "10:16 AM" },
      { session: "close", utcTime: etToUtc(15, 42), etTime: "3:42 PM" },
    ],
    offsetMinutes: 6,
    offsetReason: "Groq Qwen stagger (6m)",
    color: botColorFor("conf_qwen"),
  },
];

const SCRAPERS: ScraperDef[] = [
  {
    id: "fed_scraper",
    displayName: "Fed Scraper",
    cloud: "aws",
    session: "scraper",
    utcTimes: [
      etToUtc(6, 50),
      etToUtc(9, 50),
      etToUtc(12, 50),
      etToUtc(15, 20),
    ],
    etTimes: ["6:50 AM", "9:50 AM (T-10m)", "12:50 PM", "3:20 PM (T-10m)"],
    color: "#facc15",
    description: "Scrapes Fed speeches, FOMC releases & live remarks — firing 10m before both Open (10:00) & Close (3:30) Fed/Conf bot windows",
  },
  {
    id: "flow_scraper",
    displayName: "Flow Scraper",
    cloud: "aws",
    session: "scraper",
    utcTimes: [`${etToUtc(9, 5)}–${etToUtc(16, 50)} (15m)`],
    etTimes: ["9:05 AM–4:50 PM ET (:05/:20/:35/:50)"],
    color: "#22d3ee",
    description:
      "Runs every 15m at :05/:20/:35/:50 ET; first live write ~9:50 AM ET. Classifies directional leads vs hedges/macro, overwrites, support & multi-leg structures; only directional ASK leads can score >= 6.3 or alarm",
  },
];

const AZURE_ANALYSIS = {
  utcTime: "12:00",
  etTime: "8:00 AM",
  description: "Daily market analysis report generated before open",
};

// ── Cloud badge ───────────────────────────────────────────────────────────────

function CloudBadge({ cloud }: { cloud: Cloud }) {
  return cloud === "aws" ? (
    <span className="inline-flex items-center gap-1 font-mono text-[9px] px-1.5 py-0.5 rounded border border-orange-500/30 text-orange-400 bg-orange-500/10 uppercase tracking-wider">
      <svg className="w-2.5 h-2.5" viewBox="0 0 24 24" fill="currentColor">
        <path d="M18.75 11.35a4.32 4.32 0 0 0 .07-.72 4.4 4.4 0 0 0-8.08-2.4 3.5 3.5 0 0 0-5.49 3.56A3.5 3.5 0 0 0 7 18.5h11.5a3 3 0 0 0 .25-5.15z" />
      </svg>
      AWS
    </span>
  ) : (
    <span className="inline-flex items-center gap-1 font-mono text-[9px] px-1.5 py-0.5 rounded border border-blue-500/30 text-blue-400 bg-blue-500/10 uppercase tracking-wider">
      <svg className="w-2.5 h-2.5" viewBox="0 0 24 24" fill="currentColor">
        <path d="M19.35 10.04A7.49 7.49 0 0 0 12 4C9.11 4 6.6 5.64 5.35 8.04A5.994 5.994 0 0 0 0 14c0 3.31 2.69 6 6 6h13c2.76 0 5-2.24 5-5 0-2.64-2.05-4.78-4.65-4.96z" />
      </svg>
      Azure
    </span>
  );
}

// ── Session pill ─────────────────────────────────────────────────────────────

function SessionPill({ session }: { session: Session }) {
  if (session === "open")
    return (
      <span className="font-mono text-[9px] px-1.5 py-0.5 rounded border border-sky-500/30 text-sky-400 bg-sky-500/10 uppercase tracking-wider">
        Open
      </span>
    );
  if (session === "mid")
    return (
      <span className="font-mono text-[9px] px-1.5 py-0.5 rounded border border-emerald-500/30 text-emerald-400 bg-emerald-500/10 uppercase tracking-wider">
        Midday
      </span>
    );
  if (session === "close")
    return (
      <span className="font-mono text-[9px] px-1.5 py-0.5 rounded border border-amber-500/30 text-amber-400 bg-amber-500/10 uppercase tracking-wider">
        Close
      </span>
    );
  return (
    <span className="font-mono text-[9px] px-1.5 py-0.5 rounded border border-purple-500/30 text-purple-400 bg-purple-500/10 uppercase tracking-wider">
      Scraper
    </span>
  );
}

// ── Timeline bar helpers ─────────────────────────────────────────────────────

/** Trading day timeline: 7:00–22:00 UTC */
const TIMELINE_START_UTC = 7 * 60;
const TIMELINE_END_UTC   = 22 * 60;
const TIMELINE_MINS      = TIMELINE_END_UTC - TIMELINE_START_UTC;

function utcToMinutes(hhmm: string): number {
  const [h, m] = hhmm.split(":").map(Number);
  return h * 60 + m;
}

function timelinePct(hhmm: string, offsetMin = 0): number {
  const mins = utcToMinutes(hhmm) + offsetMin;
  return ((mins - TIMELINE_START_UTC) / TIMELINE_MINS) * 100;
}

/** Tick marks every hour from 7–22 UTC */
const TICKS = Array.from({ length: 16 }, (_, i) => {
  const totalMins = TIMELINE_START_UTC + i * 60;
  const h = Math.floor(totalMins / 60);
  const pct = (i / 15) * 100;
  return { label: `${h}:00`, pct };
});

// ── Market zone highlights ───────────────────────────────────────────────────
const MARKET_ZONES = [
  { label: "Pre-Market", startUTC: etToUtc(9, 0), endUTC: etToUtc(9, 30), color: "rgba(56,189,248,0.04)" },
  { label: "Market Open", startUTC: etToUtc(9, 30), endUTC: etToUtc(16, 0), color: "rgba(34,197,94,0.04)" },
  { label: "Close Window", startUTC: etToUtc(15, 30), endUTC: etToUtc(16, 0), color: "rgba(240,164,41,0.07)" },
];

// ── Bot row in timeline ───────────────────────────────────────────────────────

function TimelineRow({ bot, index }: { bot: BotDef; index: number }) {
  const rightLabel =
    bot.sessions.length === 1
      ? `${bot.sessions[0].etTime} ET`
      : `×${bot.sessions.length} · ${bot.sessions.map((s) => s.etTime.replace(" AM", "a").replace(" PM", "p")).join(" / ")}`;

  return (
    <motion.div
      initial={{ opacity: 0, x: -8 }}
      animate={{ opacity: 1, x: 0 }}
      transition={{ duration: 0.3, delay: index * 0.03 }}
      className="relative flex items-center gap-3 py-1.5"
    >
      {/* Bot label */}
      <div className="w-[130px] flex-shrink-0 flex items-center gap-2">
        <span
          className="w-1.5 h-1.5 rounded-full flex-shrink-0"
          style={{ backgroundColor: bot.color, boxShadow: `0 0 6px ${bot.color}` }}
        />
        <span className="font-mono text-[10px] truncate" style={{ color: bot.color }}>
          {bot.displayName}
        </span>
      </div>

      {/* Timeline track */}
      <div className="relative flex-1 h-5">
        {/* Track line */}
        <div className="absolute inset-y-[9px] inset-x-0 h-px bg-border-hi" />

        {bot.sessions.map((s) => {
          const pct = timelinePct(s.utcTime);
          return (
            <div key={s.session}>
              <motion.div
                initial={{ scale: 0 }}
                animate={{ scale: 1 }}
                transition={{ type: "spring", stiffness: 400, damping: 20, delay: 0.15 + index * 0.03 }}
                className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-3 h-3 rounded-full border-2 border-bg"
                style={{
                  left: `${pct}%`,
                  backgroundColor: bot.color,
                  boxShadow: `0 0 10px ${bot.color}80`,
                }}
                title={`${bot.displayName} (${s.session}) — ${s.utcTime} UTC / ${s.etTime} ET`}
              />
              <span
                className="absolute -top-0 font-mono text-[8px] -translate-x-1/2 whitespace-nowrap"
                style={{ left: `${pct}%`, color: bot.color + "cc" }}
              >
                {s.utcTime}
              </span>
            </div>
          );
        })}
      </div>

      {/* ET label */}
      <div className="w-[110px] flex-shrink-0 text-right">
        <span className="font-mono text-[9px] text-dim">{rightLabel}</span>
      </div>
    </motion.div>
  );
}

// ── Main page ─────────────────────────────────────────────────────────────────

export default function SchedulePage() {
  const azureBots = BOTS.filter((b) => b.cloud === "azure");
  const awsBots   = BOTS.filter((b) => b.cloud === "aws");

  const azureOpen  = azureBots.filter((b) => b.sessions.some((s) => s.session === "open"));
  const azureClose = azureBots.filter((b) => b.sessions.some((s) => s.session === "close"));

  const totalBots      = BOTS.length;
  const totalAws       = awsBots.length + SCRAPERS.length;
  const totalAzure     = azureBots.length;
  const triggersPerDay =
    BOTS.reduce((sum, b) => sum + b.sessions.length, 0) +
    SCRAPERS.reduce((sum, sc) => sum + sc.utcTimes.length, 0) +
    1; // +1 daily analysis

  return (
    <div className="max-w-[1100px] mx-auto space-y-10">

      {/* ── Hero ─────────────────────────────────────────────────────────── */}
      <section>
        <div className="overline mb-2">Infrastructure</div>
        <h1 className="text-[clamp(1.6rem,3vw,2.2rem)] font-semibold leading-tight tracking-tight text-ink">
          Bot Schedule
        </h1>
        <p className="mt-2 max-w-[560px] text-[13px] leading-relaxed text-secondary">
          Every bot, its cloud provider, session windows, and exact trigger times — all in one place. All times shown in UTC with the ET equivalent.
        </p>

        {/* Stats ribbon */}
        <div className="mt-5 flex flex-wrap gap-4">
          {[
            { label: "Total Bots", value: totalBots },
            { label: "AWS Lambda", value: totalAws },
            { label: "Azure Functions", value: totalAzure },
            { label: "Triggers / Day", value: triggersPerDay },
            { label: "Market Days / Week", value: 5 },
          ].map((s) => (
            <div key={s.label} className="card px-4 py-2.5 flex items-baseline gap-2.5">
              <span className="num text-[18px] font-semibold text-ink">{s.value}</span>
              <span className="font-mono text-[9px] text-dim uppercase tracking-widest">{s.label}</span>
            </div>
          ))}
        </div>
      </section>

      {/* ── Daily Timeline ───────────────────────────────────────────────── */}
      <section className="card p-6">
        <div className="section-head mb-5">
          <span className="overline">Daily timeline</span>
          <span className="font-mono text-[9px] text-dim ml-auto">Mon – Fri · UTC</span>
        </div>

        {/* Zone legend */}
        <div className="flex flex-wrap gap-4 mb-6">
          {MARKET_ZONES.map((z) => (
            <div key={z.label} className="flex items-center gap-1.5">
              <span className="w-3 h-2 rounded-sm" style={{ background: z.color.replace("0.04", "0.3").replace("0.07", "0.4") }} />
              <span className="font-mono text-[9px] text-dim uppercase tracking-widest">{z.label}</span>
            </div>
          ))}
          <div className="flex items-center gap-1.5">
            <span className="w-3 h-0.5 bg-border-hi rounded" />
            <span className="font-mono text-[9px] text-dim uppercase tracking-widest">Bot trigger</span>
          </div>
        </div>

        {/* Tick header */}
        <div className="relative ml-[133px] mr-[114px] h-5 mb-1">
          {TICKS.map((tick) => (
            <span
              key={tick.label}
              className="absolute -translate-x-1/2 font-mono text-[7px] text-dim"
              style={{ left: `${tick.pct}%` }}
            >
              {tick.label}
            </span>
          ))}
        </div>

        {/* Zone backgrounds */}
        <div className="relative ml-[133px] mr-[114px] h-1 mb-2 rounded overflow-hidden">
          {MARKET_ZONES.map((z) => {
            const left = timelinePct(z.startUTC);
            const right = 100 - timelinePct(z.endUTC);
            return (
              <div
                key={z.label}
                className="absolute inset-y-0"
                style={{ left: `${left}%`, right: `${right}%`, background: z.color.replace("0.04", "0.5").replace("0.07", "0.7") }}
              />
            );
          })}
        </div>

        {/* Analysis */}
        <div className="relative flex items-center gap-3 py-1.5 mb-2 border-b border-border pb-3">
          <div className="w-[130px] flex-shrink-0 flex items-center gap-2">
            <span className="w-1.5 h-1.5 rounded-full bg-purple-400 flex-shrink-0" style={{ boxShadow: "0 0 6px #c084fc" }} />
            <span className="font-mono text-[10px] text-purple-400 truncate">Analysis Report</span>
          </div>
          <div className="relative flex-1 h-5">
            <div className="absolute inset-y-[9px] inset-x-0 h-px bg-border-hi" />
            <div
              className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-3 h-3 rounded-full border-2 border-bg bg-purple-400"
              style={{ left: `${timelinePct("12:00")}%`, boxShadow: "0 0 10px #c084fc80" }}
            />
            <span className="absolute -top-0 font-mono text-[8px] -translate-x-1/2 text-purple-400/80 whitespace-nowrap" style={{ left: `${timelinePct("12:00")}%` }}>
              12:00
            </span>
          </div>
          <div className="w-[110px] flex-shrink-0 text-right">
            <span className="font-mono text-[9px] text-dim">8:00 AM ET</span>
          </div>
        </div>

        {/* Azure bots */}
        <div className="mb-1">
          <span className="font-mono text-[8px] text-blue-400/60 uppercase tracking-widest ml-[133px]">Azure ·</span>
        </div>
        {[...azureOpen, ...azureClose].map((bot, i) => (
          <TimelineRow key={bot.id} bot={bot} index={i} />
        ))}

        <div className="border-t border-border my-3" />

        {/* AWS bots */}
        <div className="mb-1">
          <span className="font-mono text-[8px] text-orange-400/60 uppercase tracking-widest ml-[133px]">AWS · Open &amp; Close</span>
        </div>
        {awsBots.map((bot, i) => (
          <TimelineRow key={bot.id} bot={bot} index={i} />
        ))}

        {/* Scrapers */}
        {SCRAPERS.map((sc, si) => (
          <motion.div
            key={sc.id}
            initial={{ opacity: 0, x: -8 }}
            animate={{ opacity: 1, x: 0 }}
            transition={{ duration: 0.3, delay: (awsBots.length + si) * 0.03 }}
            className="relative flex items-center gap-3 py-1.5"
          >
            <div className="w-[130px] flex-shrink-0 flex items-center gap-2">
              <span className="w-1.5 h-1.5 rounded-full flex-shrink-0" style={{ backgroundColor: sc.color, boxShadow: `0 0 6px ${sc.color}` }} />
              <span className="font-mono text-[10px] truncate" style={{ color: sc.color }}>
                {sc.displayName}
              </span>
            </div>
            <div className="relative flex-1 h-5">
              <div className="absolute inset-y-[9px] inset-x-0 h-px bg-border-hi" />
              {sc.utcTimes.map((t, ti) => {
                const pct = t.includes("–") ? NaN : timelinePct(t);
                if (Number.isNaN(pct)) return null;
                return (
                  <div
                    key={t}
                    className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-2 h-2 rounded-sm border border-bg"
                    style={{
                      left: `${pct}%`,
                      backgroundColor: sc.color,
                      boxShadow: `0 0 6px ${sc.color}60`,
                      opacity: 0.7 + ti * 0.06,
                    }}
                    title={`${sc.displayName} — ${t} UTC / ${sc.etTimes[ti]} ET`}
                  />
                );
              })}
              {sc.id === "flow_scraper" &&
                [9, 10, 11, 12, 13, 14, 15, 16].flatMap((h) =>
                  [5, 20, 35, 50].map((m) => {
                    const tUtc = etToUtc(h, m);
                    const hhmm = `${h}:${String(m).padStart(2, "0")}`;
                    return (
                      <div
                        key={tUtc}
                        className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-1.5 h-1.5 rounded-sm border border-bg opacity-70"
                        style={{ left: `${timelinePct(tUtc)}%`, backgroundColor: sc.color }}
                        title={`Flow Scraper — ${hhmm} ET (:05/:20/:35/:50)`}
                      />
                    );
                  })
                )}
            </div>
            <div className="w-[110px] flex-shrink-0 text-right">
              <span className="font-mono text-[9px] text-dim">
                {sc.id === "flow_scraper" ? "32× / day · 15m" : `×${sc.utcTimes.length} / day`}
              </span>
            </div>
          </motion.div>
        ))}
      </section>

      {/* ── Bot cards grid ───────────────────────────────────────────────── */}
      <section>
        <div className="section-head mb-5">
          <span className="overline">Azure Functions</span>
          <CloudBadge cloud="azure" />
        </div>

        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {azureBots.map((bot, i) => (
            <BotScheduleCard key={bot.id} bot={bot} index={i} />
          ))}
          <AnalysisCard index={azureBots.length} />
        </div>
      </section>

      <section>
        <div className="section-head mb-5">
          <span className="overline">AWS Lambda</span>
          <CloudBadge cloud="aws" />
        </div>

        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {awsBots.map((bot, i) => (
            <BotScheduleCard key={bot.id} bot={bot} index={i} />
          ))}
        </div>

        {/* Scrapers */}
        <div className="mt-5">
          <div className="section-head mb-4">
            <span className="overline">AWS Data Scrapers</span>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            {SCRAPERS.map((sc, i) => (
              <ScraperCard key={sc.id} scraper={sc} index={i} />
            ))}
          </div>
        </div>
      </section>

      {/* ── Infra legend ─────────────────────────────────────────────────── */}
      <section className="card p-5">
        <div className="section-head mb-4">
          <span className="overline">Infrastructure notes</span>
        </div>
        <div className="grid gap-4 sm:grid-cols-2 text-[12px] text-secondary leading-relaxed">
          <div>
            <p className="font-mono text-[9px] text-amber uppercase tracking-widest mb-1">Azure Functions</p>
            <p>Timer-triggered Azure Functions (Mon–Fri) broadcast Event Grid events at market open (13:30 UTC) and close (19:30 UTC). The <code className="font-mono bg-surface-hi px-1 rounded text-xs">daily-timer</code> function fans them out to <code className="font-mono bg-surface-hi px-1 rounded text-xs">open_*</code> and <code className="font-mono bg-surface-hi px-1 rounded text-xs">close_*</code> bots. All bots skip NYSE holidays automatically.</p>
          </div>
          <div>
            <p className="font-mono text-[9px] text-orange-400 uppercase tracking-widest mb-1">AWS Lambda + EventBridge</p>
            <p>All AWS schedules use DST-aware <code className="font-mono bg-surface-hi px-1 rounded text-xs">America/New_York</code> rules: Fed/Flow/Confluence bots run at 10:10+ AM and 3:36+ PM ET (Gemini +0/+6/+12m, Groq conf +2m/+6m), while <code className="font-mono bg-surface-hi px-1 rounded text-xs">flow_short_gptoss</code> runs 3×/day (10:12 AM, 12:48 PM, 3:48 PM ET). Flow Scraper runs every 15m at :05/:20/:35/:50 ET (9:05 AM–4:50 PM; first live write ~9:50 AM). Fed Scraper fires 10m ahead of both main bot windows (9:50 AM &amp; 3:20 PM ET).</p>
          </div>
          <div>
            <p className="font-mono text-[9px] text-purple-400 uppercase tracking-widest mb-1">Analysis Report</p>
            <p>An independent Azure Function generates a daily AI market research report at 12:00 UTC (8 AM ET) — before market open — using the same Cosmos DB backend.</p>
          </div>
          <div>
            <p className="font-mono text-[9px] text-secondary uppercase tracking-widest mb-1">DST Note</p>
            <p>Azure timers run in fixed UTC (13:30 / 19:30 UTC = 10:00 AM / 3:30 PM EDT, or 9:00 AM / 2:30 PM EST). AWS EventBridge schedules are DST-aware <code className="font-mono bg-surface-hi px-1 rounded text-xs">America/New_York</code>, so 10:10+ AM / 3:36+ PM ET trigger times hold year-round across both DST and standard time.</p>
          </div>
        </div>
      </section>
    </div>
  );
}

// ── Bot schedule card ─────────────────────────────────────────────────────────

function BotScheduleCard({ bot, index }: { bot: BotDef; index: number }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, delay: index * 0.04 }}
      className="card bot-card p-4 pl-5 relative overflow-hidden"
      style={{ borderLeftColor: bot.color }}
    >
      {/* Glow */}
      <div
        className="absolute inset-0 opacity-[0.03] pointer-events-none"
        style={{ background: `radial-gradient(circle at 10% 50%, ${bot.color}, transparent 70%)` }}
      />

      {/* Top row */}
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5 flex-wrap">
            <span className="font-mono text-[12px] font-semibold leading-tight truncate" style={{ color: bot.color }}>
              {bot.displayName}
            </span>
            {bot.sessions.map((s) => (
              <SessionPill key={s.session} session={s.session} />
            ))}
          </div>
          <div className="flex items-center gap-1.5 mt-0.5 flex-wrap">
            <span className="font-mono text-[9px] text-dim uppercase tracking-widest">{bot.strategy}</span>
            <span className="text-dim text-[9px]">·</span>
            <CloudBadge cloud={bot.cloud} />
          </div>
        </div>
      </div>

      {/* Time block */}
      {bot.sessions.length === 1 ? (
        <div className="mt-3 flex gap-3">
          <div className="flex-1 bg-surface rounded-md px-3 py-2 border border-border">
            <div className="font-mono text-[8px] text-dim uppercase tracking-widest mb-0.5">UTC</div>
            <div className="num text-[15px] font-semibold text-ink">{bot.sessions[0].utcTime}</div>
          </div>
          <div className="flex-1 bg-surface rounded-md px-3 py-2 border border-border">
            <div className="font-mono text-[8px] text-dim uppercase tracking-widest mb-0.5">Eastern</div>
            <div className="num text-[15px] font-semibold text-ink">{bot.sessions[0].etTime}</div>
          </div>
        </div>
      ) : (
        <div className={`mt-3 grid gap-2 ${bot.sessions.length >= 3 ? "grid-cols-3" : "grid-cols-2"}`}>
          {bot.sessions.map((s) => (
            <div key={s.session} className="bg-surface rounded-md px-3 py-2 border border-border">
              <div className="flex items-center justify-between mb-0.5">
                <span className="font-mono text-[8px] text-dim uppercase tracking-widest">{s.session}</span>
                <span className="font-mono text-[8px] text-dim">UTC</span>
              </div>
              <div className="num text-[14px] font-semibold text-ink">{s.utcTime}</div>
              <div className="font-mono text-[9px] text-dim mt-0.5">{s.etTime} ET</div>
            </div>
          ))}
        </div>
      )}

      {/* Model + provider */}
      <div className="mt-3 flex flex-col gap-1">
        <div className="flex items-center gap-2">
          <span className="font-mono text-[8px] text-dim uppercase w-14 tracking-widest flex-shrink-0">Model</span>
          <span className="font-mono text-[10px] text-secondary truncate">{bot.model}</span>
        </div>
        <div className="flex items-center gap-2">
          <span className="font-mono text-[8px] text-dim uppercase w-14 tracking-widest flex-shrink-0">Via</span>
          <span className="font-mono text-[10px] text-secondary truncate">{bot.provider}</span>
        </div>
        <div className="flex items-center gap-2">
          <span className="font-mono text-[8px] text-dim uppercase w-14 tracking-widest flex-shrink-0">Days</span>
          <span className="font-mono text-[10px] text-secondary">Mon – Fri</span>
        </div>
        {bot.offsetMinutes !== undefined && bot.offsetMinutes > 0 && (
          <div className="flex items-center gap-2">
            <span className="font-mono text-[8px] text-dim uppercase w-14 tracking-widest flex-shrink-0">Offset</span>
            <span className="font-mono text-[10px] text-amber">
              +{bot.offsetMinutes} min ({bot.offsetReason ?? "stagger"})
            </span>
          </div>
        )}
      </div>
    </motion.div>
  );
}

function AnalysisCard({ index }: { index: number }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, delay: index * 0.04 }}
      className="card bot-card p-4 pl-5 relative overflow-hidden"
      style={{ borderLeftColor: "#c084fc" }}
    >
      <div className="absolute inset-0 opacity-[0.03] pointer-events-none" style={{ background: "radial-gradient(circle at 10% 50%, #c084fc, transparent 70%)" }} />

      <div className="flex items-start gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5 flex-wrap">
            <span className="font-mono text-[12px] font-semibold leading-tight text-purple-400">Analysis Report</span>
            <span className="font-mono text-[9px] px-1.5 py-0.5 rounded border border-purple-500/30 text-purple-400 bg-purple-500/10 uppercase tracking-wider">Pre-Market</span>
          </div>
          <div className="flex items-center gap-1.5 mt-0.5">
            <span className="font-mono text-[9px] text-dim uppercase tracking-widest">Daily AI Research</span>
            <span className="text-dim text-[9px]">·</span>
            <CloudBadge cloud="azure" />
          </div>
        </div>
      </div>

      <div className="mt-3 flex gap-3">
        <div className="flex-1 bg-surface rounded-md px-3 py-2 border border-border">
          <div className="font-mono text-[8px] text-dim uppercase tracking-widest mb-0.5">UTC</div>
          <div className="num text-[15px] font-semibold text-ink">{AZURE_ANALYSIS.utcTime}</div>
        </div>
        <div className="flex-1 bg-surface rounded-md px-3 py-2 border border-border">
          <div className="font-mono text-[8px] text-dim uppercase tracking-widest mb-0.5">Eastern</div>
          <div className="num text-[15px] font-semibold text-ink">{AZURE_ANALYSIS.etTime}</div>
        </div>
      </div>

      <div className="mt-3 flex flex-col gap-1">
        <div className="flex items-center gap-2">
          <span className="font-mono text-[8px] text-dim uppercase w-14 tracking-widest flex-shrink-0">Model</span>
          <span className="font-mono text-[10px] text-secondary">Gemini / GPT-OSS</span>
        </div>
        <div className="flex items-center gap-2">
          <span className="font-mono text-[8px] text-dim uppercase w-14 tracking-widest flex-shrink-0">Via</span>
          <span className="font-mono text-[10px] text-secondary">Azure Functions</span>
        </div>
        <div className="flex items-center gap-2">
          <span className="font-mono text-[8px] text-dim uppercase w-14 tracking-widest flex-shrink-0">Days</span>
          <span className="font-mono text-[10px] text-secondary">Mon – Fri</span>
        </div>
      </div>
    </motion.div>
  );
}

function ScraperCard({ scraper, index }: { scraper: ScraperDef; index: number }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, delay: index * 0.04 }}
      className="card bot-card p-4 pl-5 relative overflow-hidden"
      style={{ borderLeftColor: scraper.color }}
    >
      <div className="absolute inset-0 opacity-[0.03] pointer-events-none" style={{ background: `radial-gradient(circle at 10% 50%, ${scraper.color}, transparent 70%)` }} />

      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5 flex-wrap">
            <span className="font-mono text-[12px] font-semibold" style={{ color: scraper.color }}>{scraper.displayName}</span>
            <SessionPill session="scraper" />
          </div>
          <div className="flex items-center gap-1.5 mt-0.5">
            <span className="font-mono text-[9px] text-dim uppercase tracking-widest">Signal feed</span>
            <span className="text-dim text-[9px]">·</span>
            <CloudBadge cloud="aws" />
          </div>
        </div>
      </div>

      <p className="mt-2 font-mono text-[9px] text-secondary leading-relaxed">{scraper.description}</p>

      <div className="mt-3">
        <div className="font-mono text-[8px] text-dim uppercase tracking-widest mb-1.5">Trigger times (UTC)</div>
        <div className="flex flex-wrap gap-1.5">
          {scraper.utcTimes.map((t, i) => (
            <div key={t} className="flex flex-col items-center bg-surface border border-border rounded px-2 py-1">
              <span className="num text-[11px] font-semibold text-ink">{t}</span>
              <span className="font-mono text-[7px] text-dim mt-0.5">{scraper.etTimes[i]}</span>
            </div>
          ))}
        </div>
      </div>

      <div className="mt-3 flex items-center gap-2">
        <span className="font-mono text-[8px] text-dim uppercase w-14 tracking-widest flex-shrink-0">Output</span>
        <span className="font-mono text-[10px] text-secondary">S3 → Lambda injection</span>
      </div>
      <div className="flex items-center gap-2 mt-1">
        <span className="font-mono text-[8px] text-dim uppercase w-14 tracking-widest flex-shrink-0">Days</span>
        <span className="font-mono text-[10px] text-secondary">Mon – Fri</span>
      </div>
    </motion.div>
  );
}
