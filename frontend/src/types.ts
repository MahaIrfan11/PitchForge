// Mirrors backend/pitchforge/models.py. Keep the two in step.

export type VerdictLabel = "PITCH" | "MAYBE" | "SKIP" | "LOW_DATA";
export type HookStrength = "strong" | "thin" | "forced";
export type CriticVerdict = "kill" | "revise" | "survives";

export interface StorySignal {
  type: string;
  summary: string;
  date_text: string | null;
  evidence_quote: string;
  source_url: string | null;
  quote_verified: boolean;
}

export interface Article {
  title: string;
  url: string;
  domain: string;
  outlet_tier: string;
  published: string | null;
}

export interface CompanyProfile {
  name: string;
  domain: string;
  sector: string;
  description: string;
  geography: string | null;
  size_estimate: string;
  story_signals: StorySignal[];
  pages_scraped: string[];
  extracted_chars: number;
  extraction_quality: string;
}

export interface CoverageReport {
  article_count: number;
  distinct_outlets: number;
  highest_tier: string;
  articles: Article[];
  queries_used: string[];
  providers_ok: string[];
  providers_failed: string[];
  provider_errors: Record<string, string>;
  checked: boolean;
  ambiguous: boolean;
}

export interface Scores {
  story_signals: number;
  articles_found: number;
}

export interface Verdict {
  label: VerdictLabel;
  reason: string;
  scores: Scores | null;
  profile: CompanyProfile | null;
  coverage: CoverageReport | null;
  evidence: string[];
}

export interface HookCandidate {
  topic: string;
  why_now: string;
  company_angle: string;
  strength: HookStrength;
  source_title: string;
  source_url: string;
  source_domain: string;
  published: string;
  days_old: number;
}

export interface PitchDraft {
  subject: string;
  body: string;
  angle: string;
  proof_points: string[];
  target_outlets: string[];
}

export interface Objection {
  problem: string;
  quote: string;
  fix: string;
}

export interface Critique {
  verdict: CriticVerdict;
  objections: Objection[];
  note: string | null;
}

export interface PitchRound {
  number: number;
  draft: PitchDraft;
  critique: Critique;
}

export interface PitchResult {
  final: PitchDraft | null;
  survived: boolean;
  rounds: PitchRound[];
  note: string | null;
}

export interface LeadRun {
  id: string;
  url: string;
  status: string;
  created_at: string;
  duration_ms: number | null;
  error: string | null;
  qualification: Verdict | null;
  hooks: HookCandidate[];
  hooks_note: string | null;
  pitch: PitchResult | null;
}
