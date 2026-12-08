// TypeScript mirrors of backend/app/models.py. Dates are ISO strings.

export type Status = "confirmed" | "reported" | "estimated" | "unverified";
export type Category = "lodging" | "activities" | "food" | "transport";
export type SourceQuality = "official" | "third_party";

// Fields added after M5 are optional: older trips and the M5 fixtures lack them.
export interface Claim {
  value: string | null;
  status: Status;
  source_url: string | null;
  quote?: string | null;
  basis?: string | null;
  source_quality?: SourceQuality | null;
  corroborated_by?: string[];
}

export interface TravelFromLodging {
  from_option_id: string;
  from_name: string;
  minutes: number;
  km?: number | null;
  mode: string;
  source: string;
  status?: string;
}

export interface Advisory {
  country: string;
  topic: string;
  title: string;
  severity: "info" | "warning" | "critical" | string;
  detail: Claim;
}

export interface Option {
  id: string;
  city: string;
  category: Category;
  name: string;
  description: string;
  tags: string[];
  price: Claim;
  price_usd: number | null;
  price_unit: string;
  hours: Claim;
  open_hours: Record<string, string[]> | null;
  age_restriction: Claim;
  accessibility: Claim;
  address: Claim;
  lat: number | null;
  lng: number | null;
  est_duration_min: number | null;
  transport_notes: string;
  sources: string[];
  fit_score: number | null;
  fit_breakdown: Record<string, number>;
  gaps: string[];
  website?: string | null;
  duration?: Claim | null;
  departures?: string[];
  viable?: boolean | null;
  viability?: string[];
  travel_from_lodging?: TravelFromLodging | null;
}

export interface Traveler {
  age: number | null;
  notes: string;
}

export interface Stop {
  city: string;
  country: string;
  nights: number | null;
  lat?: number | null;
  lng?: number | null;
}

export interface Budget {
  amount: number | null;
  currency: string;
  scope: "per_person" | "total";
  excludes: string;
}

export interface Priorities {
  budget: number;
  interests: number;
  accessibility: number;
  proximity: number;
}

export interface Conflict {
  issue: string;
  severity: "info" | "warning" | "blocker";
  suggestion: string;
}

export interface InterviewQuestion {
  id: string;
  question: string;
  why: string;
  choices: string[];
  allow_free_text: boolean;
}

export interface Answer {
  question_id: string;
  answer: string;
}

export interface TripBrief {
  travelers: Traveler[];
  origin: string;
  stops: Stop[];
  start_date: string | null;
  end_date: string | null;
  budget: Budget;
  interests: string[];
  constraints: string[];
  priorities: Priorities;
  conflicts: Conflict[];
  open_questions: string[];
  day_start?: string | null;
  day_end?: string | null;
  max_transit_min_per_day?: number | null;
  pace?: Pace | null;
}

export type Pace = "relaxed" | "moderate" | "packed";

export interface InterviewResult {
  brief: TripBrief;
  questions: InterviewQuestion[];
  conflicts: Conflict[];
  complete: boolean;
}

export interface ItineraryItem {
  id: string;
  option_id: string;
  day: string;
  start: string;
  end: string;
  travel_from_prev_min: number | null;
  locked: boolean;
  note: string;
  timing?: Timing;
  timing_notes?: string[];
}

export type Timing = "researched" | "estimated" | "placeholder" | "user";

export interface CheckIssue {
  item_id: string | null;
  kind:
    | "overlap"
    | "closed"
    | "travel"
    | "overload"
    | "outside_trip"
    | "day_window"
    | "transit_limit"
    | "age"
    | "access"
    | "over_budget";
  message: string;
}

export interface Unscheduled {
  option_id: string;
  reason: string;
}

export interface BudgetLine {
  option_id: string;
  name?: string;
  usd?: number | null;
  [key: string]: unknown;
}

export interface BudgetSummary {
  total_usd: number;
  budget_usd?: number | null;
  status?: "within" | "over" | "unknown" | string;
  status_label?: string;
  lines?: BudgetLine[];
  unknown?: string[];
  fx_source?: string;
}

export interface EditResult {
  items: ItineraryItem[];
  issues: CheckIssue[];
  unscheduled?: Unscheduled[];
  budget?: BudgetSummary | null;
}

export interface Trip {
  id: string;
  created_at: string;
  title: string;
  form: Record<string, string>;
  brief: TripBrief;
  questions: InterviewQuestion[];
  answers: Answer[];
  options: Option[];
  saved: string[];
  itinerary: ItineraryItem[];
  issues: CheckIssue[];
  hidden?: string[];
  essentials?: Advisory[];
  unscheduled?: Unscheduled[];
}

export interface TripSummary {
  id: string;
  title: string;
  created_at: string;
}

export interface ItineraryResult {
  items: ItineraryItem[];
  issues: CheckIssue[];
  unscheduled?: Unscheduled[];
  budget?: BudgetSummary | null;
}

export type InterviewForm = Record<string, string>;

export interface TabProps {
  trip: Trip;
  onTripChange: (trip: Trip) => void;
}
