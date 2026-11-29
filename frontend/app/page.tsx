"use client";

import { useEffect, useState } from "react";
import { DEMO_CASES } from "./demoCases";
import type { PipelineResponse, PortfolioMetrics } from "./types";

const base = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" });

export default function Home() {
  const [index, setIndex] = useState(0);
  const fixture = DEMO_CASES[index];
  const [amount, setAmount] = useState(fixture.transaction.amount_inr);
  const [result, setResult] = useState<PipelineResponse | null>(null);
  const [portfolio, setPortfolio] = useState<PortfolioMetrics | null>(null);
  const [error, setError] = useState("");
  const [portfolioError, setPortfolioError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    fetch(base + "/api/portfolio", { signal: controller.signal }).then(async response => {
      if (!response.ok) throw new Error("Portfolio report unavailable");
      setPortfolio(await response.json());
    }).catch(e => { if (!controller.signal.aborted) setPortfolioError(String(e)); });
    return () => controller.abort();
  }, []);

  async function run() {
    setBusy(true);
    setError("");
    setResult(null);
    try {
      const response = await fetch(base + "/api/analyze", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...fixture.transaction, amount_inr: amount }),
      });
      if (!response.ok) throw new Error((await response.json()).detail || response.statusText);
      setResult(await response.json());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not reach risk engine");
    } finally { setBusy(false); }
  }

  return <main className="desk">
    <header><span>AEGIS / SWARM</span><span>Payments risk operations</span></header>
    <h1>Decision inspector</h1>
    <section><h2>Transaction replay</h2><fieldset disabled={busy}>
      <label>Fixture <select value={index} onChange={e => {
        const i = Number(e.target.value); setIndex(i); setAmount(DEMO_CASES[i].transaction.amount_inr);
        setResult(null); setError("");
      }}>{DEMO_CASES.map((c, i) => <option key={c.id} value={i}>{c.label}</option>)}</select></label>
      <p>{fixture.description}</p>
      <label>What-if amount · {inr.format(amount)}<input type="range" min="1" max="150000" value={amount}
        onChange={e => { setAmount(Number(e.target.value)); setResult(null); }} /></label>
      <button onClick={run}>{busy ? "Evaluating…" : "Evaluate transaction"}</button>
    </fieldset>{error && <p role="alert">{error}</p>}</section>
    {result && <section aria-live="polite"><header><h2>{result.decision.action}</h2>
      <strong>{result.execution_mode.toUpperCase()}</strong></header>
      <p>{result.decision.triggered_rule} · {inr.format(result.evaluated_gmv_inr)} evaluated</p>
      <p>{result.decision.reasoning}</p>
      <h3>Probability calibration</h3><p>{result.calibration.raw_probability.toFixed(4)} → {result.calibration.calibrated_probability.toFixed(4)}
      {" · "}{result.calibration.method} · {result.calibration.validation_rows} validation rows</p>
      <h3>Detector and critic</h3><p>{result.detector.execution.mode} · {result.detector.fraud_hypothesis}</p>
      <p>{result.critic.execution.mode} · {result.critic.verdict} · {result.critic.critic_reasoning}</p>
      <details><summary>MCP evidence · {result.point_in_time_status}</summary>
        <p>Cutoff · {result.as_of || "Timestamp unavailable"}</p>
        {Object.entries(result.evidence.tool_status).map(([tool, status]) => <div key={tool}>{tool} · {status}</div>)}
        <pre>{JSON.stringify(result.evidence, null, 2)}</pre></details>
      <details open><summary>Stage latency · {result.latency_ms.pipeline.toFixed(2)} ms total</summary>
        {Object.entries(result.latency_ms).filter(([k]) => k !== "pipeline").map(([k, ms]) =>
          <div className="stage" key={k}><span>{k}</span><meter min={0} max={result.latency_ms.pipeline} value={ms} />
          <span>{ms.toFixed(2)} ms</span></div>)}</details>
    </section>}
    <section><h2>Held-out portfolio</h2>{portfolio ? <>
      <p>{portfolio.test_rows} synthetic payments · {portfolio.backend} · deterministic replay</p>
      <p>Brier {portfolio.raw_brier.toFixed(5)} → {portfolio.calibrated_brier.toFixed(5)} · AP {portfolio.average_precision?.toFixed(4) ?? "n/a"} · ROC-AUC {portfolio.roc_auc?.toFixed(4) ?? "n/a"} · hard-block recall {(100 * portfolio.hard_block_recall).toFixed(1)}%</p>
      <dl>{Object.entries({"Legitimate GMV blocked": portfolio.legitimate_blocked_gmv,
        "Legitimate GMV challenged under R4": portfolio.r4_challenged_gmv,
        "Expected loss saved vs binary policy": portfolio.expected_loss_saved}).map(([name, value]) =>
        <div key={name}><dt>{name}</dt><dd>{inr.format(value)}</dd></div>)}</dl>
      <p>Expected loss uses the replay’s intervention and margin assumptions. A negative value means higher modeled loss.</p>
      <a href={base + "/api/evaluation"}>Open full evaluation JSON ↗</a>
    </> : <p>{portfolioError || "Loading portfolio…"}</p>}</section>
  </main>;
}
