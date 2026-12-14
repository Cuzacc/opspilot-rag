// k6 load test for the OpsPilot-RAG chat endpoint.
// Run:  k6 run -e BASE_URL=http://localhost:8000 tests/load/k6-chat-load.js
// Run it against local-fallback mode (GEMINI_API_KEY unset): the 200 ms p95 threshold measures
// the RAG service itself, not the Gemini API, and the test then costs nothing.
import http from "k6/http";
import { check, sleep } from "k6";
import { Rate, Trend } from "k6/metrics";

const BASE_URL = __ENV.BASE_URL || "http://localhost:8000";

const chatErrors = new Rate("chat_errors");
const retrievalMs = new Trend("rag_retrieval_ms", true);

const QUESTIONS = [
  "Pod stuck in CrashLoopBackOff after deploy",
  "Container OOMKilled with exit code 137",
  "p95 latency spiked on the checkout API",
  "Redis evicted_keys increasing, hit ratio dropping",
  "Postgres FATAL too many clients already",
  "ArgoCD application stuck OutOfSync",
  "TLS certificate expired x509 error on ingress",
  "HPA not scaling, targets show unknown",
];

export const options = {
  scenarios: {
    ramp_to_50: {
      executor: "ramping-vus",
      startVUs: 0,
      stages: [
        { duration: "30s", target: 10 },
        { duration: "1m", target: 50 },
        { duration: "2m", target: 50 },
        { duration: "30s", target: 0 },
      ],
      gracefulRampDown: "10s",
    },
  },
  thresholds: {
    http_req_duration: ["p(95)<200"],
    http_req_failed: ["rate<0.01"],
    chat_errors: ["rate<0.01"],
    checks: ["rate>0.99"],
  },
};

export function setup() {
  const res = http.get(`${BASE_URL}/ready`);
  if (res.status !== 200) {
    throw new Error(`API not ready at ${BASE_URL}: HTTP ${res.status}`);
  }
}

export default function () {
  const question = QUESTIONS[Math.floor(Math.random() * QUESTIONS.length)];
  const res = http.post(
    `${BASE_URL}/api/v1/chat`,
    JSON.stringify({ question, top_k: 3 }),
    { headers: { "Content-Type": "application/json" }, tags: { endpoint: "chat" } },
  );

  const ok = check(res, {
    "status is 200": (r) => r.status === 200,
    "has answer": (r) => r.json("answer") !== undefined && r.json("answer").length > 0,
    "has sources": (r) => Array.isArray(r.json("sources")) && r.json("sources").length > 0,
  });
  chatErrors.add(!ok);
  if (res.status === 200) {
    retrievalMs.add(res.json("retrieval_ms"));
  }
  sleep(Math.random() * 0.5 + 0.25);
}
