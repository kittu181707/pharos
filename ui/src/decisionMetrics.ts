// The API's milestone baseline_week is a handoff boundary. Installation and
// testing happen after it; do not label this value as energization/completion.
export function baselineHandoffMetric(baselineWeek: number | null | undefined) {
  return { label: "Baseline handoff week", value: baselineWeek ?? "—" };
}
