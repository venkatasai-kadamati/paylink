type Day = { day: string; received: number; sent: number };
const money = (cents: number) => (cents / 100).toLocaleString("en-US", {
  style: "currency", currency: "USD",
});
const label = (day: string) => new Date(day + "T12:00:00").toLocaleDateString("en-US", {
  month: "short", day: "numeric",
});

/** A view of the existing workspace series; no additional startup request. */
export function OverviewChart({ daily, hidden }: { daily: Day[]; hidden: boolean }) {
  if (!daily.length) return null;
  const maximum = Math.max(100, ...daily.flatMap(day => [Number(day.received), Number(day.sent)]));
  const amount = (cents: number) => hidden ? "Amounts hidden" : money(cents);
  return <figure className="overview-chart">
    <figcaption>
      <span>Account movements</span>
      <span>{daily.length} days</span>
    </figcaption>
    <div className="overview-chart-plot" aria-hidden="true">
      <div className="overview-chart-scale">
        <span>{hidden ? "••••" : money(maximum)}</span>
        <span>{hidden ? "••••" : "$0"}</span>
      </div>
      <div className="overview-chart-days" style={{ gridTemplateColumns: `repeat(${daily.length}, minmax(0, 1fr))` }}>
        {daily.map(day => <div className="overview-chart-day" key={day.day}>
          <div className="overview-chart-pair">
            <i className="overview-chart-in" style={{ height: hidden ? 0 : Number(day.received) / maximum * 100 + "%" }} />
            <i className="overview-chart-out" style={{ height: hidden ? 0 : Number(day.sent) / maximum * 100 + "%" }} />
          </div>
          <span>{new Date(day.day + "T12:00:00").toLocaleDateString("en-US", { weekday: "narrow" })}</span>
        </div>)}
      </div>
      {hidden && <span className="overview-chart-mask">Amounts hidden</span>}
    </div>
    <div className="overview-chart-legend" aria-hidden="true">
      <span><i className="overview-chart-in" />Received</span>
      <span><i className="overview-chart-out" />Sent</span>
    </div>
    <p>Includes between-account transfers.</p>
    <dl className="sr-only">
      {daily.map(day => <div key={day.day}>
        <dt>{label(day.day)}</dt>
        <dd>Received: {amount(Number(day.received))}. Sent: {amount(Number(day.sent))}.</dd>
      </div>)}
    </dl>
  </figure>;
}
