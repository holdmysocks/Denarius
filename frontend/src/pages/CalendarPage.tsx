import { useMemo, useState } from "react";
import { AlertTriangle, CalendarDays } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { EmptyState } from "@/components/ui/empty-state";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  useCashFlowCalendar,
  useSetLowBalanceThreshold,
  type CalendarAccount,
  type CalendarDay,
} from "@/api/planning";
import { buildMonthGrids, compactCurrency } from "@/lib/calendar";
import { cn, formatCurrency, formatDate } from "@/lib/utils";

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const ALL = "all";

/** The day's figures for the selected account, or the liquid total. */
function view(day: CalendarDay, accountId: string) {
  return accountId === ALL ? day : day.accounts[accountId];
}

function ThresholdRow({ account }: { account: CalendarAccount }) {
  const setThreshold = useSetLowBalanceThreshold();
  const saved = account.low_balance_threshold;
  const [value, setValue] = useState(saved === null ? "" : String(saved));
  const [error, setError] = useState<string | null>(null);

  const parsed = value.trim() === "" ? null : Number(value);
  const invalid = parsed !== null && !Number.isFinite(parsed);
  const dirty = !invalid && parsed !== saved;

  function save() {
    setError(null);
    setThreshold.mutate(
      { accountId: account.id, threshold: parsed },
      { onError: () => setError("Couldn't save.") },
    );
  }

  return (
    <div className="flex items-center gap-3 py-2 border-b last:border-0">
      <span className="h-2.5 w-2.5 rounded-full shrink-0" style={{ backgroundColor: account.color }} />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium truncate">{account.name}</p>
        <p className="text-xs text-muted-foreground tabular-nums">
          Lowest {formatCurrency(account.min_balance)} on {formatDate(account.min_balance_date)}
          {account.first_low_date && (
            <span className="text-destructive"> · below threshold from {formatDate(account.first_low_date)}</span>
          )}
          {error && <span className="text-destructive"> · {error}</span>}
        </p>
      </div>
      <Input
        type="number"
        step="0.01"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        placeholder="No warning"
        aria-label={`Low-balance threshold for ${account.name}`}
        className="w-28 h-8 text-right"
      />
      <Button size="sm" variant="outline" className="h-8" disabled={!dirty || setThreshold.isPending} onClick={save}>
        Save
      </Button>
    </div>
  );
}

export default function CalendarPage() {
  const [days, setDays] = useState(60);
  const [accountId, setAccountId] = useState(ALL);
  const [selectedDate, setSelectedDate] = useState<string | null>(null);
  const { data, isLoading, isError } = useCashFlowCalendar(days);

  const grids = useMemo(() => buildMonthGrids(data?.days ?? []), [data]);

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-16">
        <div className="h-8 w-8 rounded-full border-4 border-primary border-t-transparent animate-spin" />
      </div>
    );
  }
  if (isError || !data) {
    return (
      <div className="p-3 sm:p-6">
        <div className="rounded-md bg-destructive/10 border border-destructive/30 text-destructive text-sm px-4 py-3">
          Failed to load the cash-flow calendar.
        </div>
      </div>
    );
  }

  // A selected account may disappear when the data reloads.
  const activeAccountId = accountId !== ALL && data.accounts.some((a) => a.id === accountId) ? accountId : ALL;
  const account = data.accounts.find((a) => a.id === activeAccountId) ?? null;
  const accountNames = new Map(data.accounts.map((a) => [a.id, a.name]));

  const startBalance = account ? account.start_balance : data.start_balance;
  const minBalance = account ? account.min_balance : data.min_balance;
  const minDate = account ? account.min_balance_date : data.min_balance_date;
  const lowDays = data.days.filter((d) => view(d, activeAccountId).is_low);
  const selected = data.days.find((d) => d.date === selectedDate) ?? null;
  const selectedEvents = selected
    ? selected.events.filter((e) => activeAccountId === ALL || e.account_id === activeAccountId)
    : [];

  return (
    <div className="p-3 sm:p-6 space-y-4 sm:space-y-6 max-w-5xl mx-auto">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Cash-flow calendar</h1>
          <p className="text-muted-foreground text-sm">
            Projected balances from your recurring items, starting from today&apos;s balances.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Select value={activeAccountId} onValueChange={setAccountId}>
            <SelectTrigger className="w-44 h-9" aria-label="Account">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>All liquid accounts</SelectItem>
              {data.accounts.map((a) => (
                <SelectItem key={a.id} value={a.id}>
                  {a.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <div className="flex gap-1 rounded-md border p-0.5">
            {[30, 60, 90].map((n) => (
              <Button
                key={n}
                variant={days === n ? "secondary" : "ghost"}
                size="sm"
                className="h-7 px-2.5 text-xs"
                onClick={() => setDays(n)}
              >
                {n}d
              </Button>
            ))}
          </div>
        </div>
      </div>

      {data.accounts.length === 0 ? (
        <Card>
          <CardContent>
            <EmptyState
              icon={<CalendarDays />}
              title="Nothing to project yet"
              description="Add a checking, savings or cash account and some recurring items to see your balance day by day."
            />
          </CardContent>
        </Card>
      ) : (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
            <Card>
              <CardContent className="pt-5 pb-4">
                <p className="text-xs text-muted-foreground mb-1">Balance today</p>
                <p className="text-xl font-bold tabular-nums">{formatCurrency(startBalance)}</p>
                <p className="text-xs text-muted-foreground mt-0.5">{account ? account.name : "Checking, savings and cash"}</p>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-5 pb-4">
                <p className="text-xs text-muted-foreground mb-1">Lowest point</p>
                <p className={cn("text-xl font-bold tabular-nums", minBalance < 0 && "text-destructive")}>
                  {formatCurrency(minBalance)}
                </p>
                <p className="text-xs text-muted-foreground mt-0.5">on {formatDate(minDate)}</p>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-5 pb-4">
                <p className="text-xs text-muted-foreground mb-1">Low-balance days</p>
                <p className={cn("text-xl font-bold tabular-nums", lowDays.length > 0 && "text-destructive")}>
                  {lowDays.length}
                </p>
                <p className="text-xs text-muted-foreground mt-0.5">
                  {lowDays.length > 0
                    ? `first on ${formatDate(lowDays[0].date)}`
                    : data.accounts.some((a) => a.low_balance_threshold !== null)
                      ? `none in the next ${days} days`
                      : "set a threshold below to get warned"}
                </p>
              </CardContent>
            </Card>
          </div>

          {grids.map((grid) => (
            <Card key={grid.key} data-testid="calendar-month">
              <CardHeader className="pb-2">
                <CardTitle className="text-base">{grid.label}</CardTitle>
              </CardHeader>
              <CardContent className="px-2 sm:px-6">
                <div className="grid grid-cols-7 gap-1 text-center text-[10px] sm:text-xs font-medium text-muted-foreground mb-1">
                  {WEEKDAYS.map((d) => (
                    <div key={d}>{d}</div>
                  ))}
                </div>
                <div className="grid grid-cols-7 gap-1">
                  {grid.weeks.flat().map((cell, i) => {
                    if (!cell) return <div key={`pad-${i}`} />;
                    if (!cell.item) {
                      return (
                        <div
                          key={cell.date}
                          className="min-h-[3.25rem] sm:min-h-[4.5rem] rounded-md border border-dashed p-1 text-[10px] sm:text-xs text-muted-foreground/50"
                        >
                          {cell.day}
                        </div>
                      );
                    }
                    const figures = view(cell.item, activeAccountId);
                    const isSelected = cell.date === selectedDate;
                    return (
                      <button
                        key={cell.date}
                        type="button"
                        onClick={() => setSelectedDate(isSelected ? null : cell.date)}
                        aria-pressed={isSelected}
                        aria-label={`${formatDate(cell.date)}: balance ${formatCurrency(figures.balance)}${figures.is_low ? ", below threshold" : ""}`}
                        className={cn(
                          "min-h-[3.25rem] sm:min-h-[4.5rem] rounded-md border p-1 text-left transition-colors hover:border-primary",
                          figures.is_low && "bg-destructive/10 border-destructive/40",
                          isSelected && "ring-2 ring-primary",
                          cell.date === data.start && "border-primary",
                        )}
                      >
                        <div className="flex items-center justify-between text-[10px] sm:text-xs">
                          <span className={cn("font-medium", cell.date === data.start && "text-primary")}>{cell.day}</span>
                          {figures.is_low && <AlertTriangle className="h-3 w-3 text-destructive" />}
                        </div>
                        <div
                          className={cn(
                            "text-[11px] sm:text-sm font-semibold tabular-nums leading-tight",
                            figures.balance < 0 && "text-destructive",
                          )}
                        >
                          {compactCurrency(figures.balance)}
                        </div>
                        <div className="text-[9px] sm:text-[11px] tabular-nums leading-tight">
                          {figures.inflow > 0 && (
                            <span className="text-emerald-600 mr-1">+{compactCurrency(figures.inflow)}</span>
                          )}
                          {figures.outflow > 0 && (
                            <span className="text-destructive">−{compactCurrency(figures.outflow)}</span>
                          )}
                        </div>
                      </button>
                    );
                  })}
                </div>
                {selected && selected.date.startsWith(grid.key) && (
            <div data-testid="calendar-day-detail" className="mt-4 rounded-md border p-3">
              <div className="pb-2">
                <p className="text-sm font-semibold">{formatDate(selected.date)}</p>
                <p className="text-xs text-muted-foreground tabular-nums">
                  Ends the day at {formatCurrency(view(selected, activeAccountId).balance)}
                </p>
              </div>
              <div>
                {selectedEvents.length === 0 ? (
                  <p className="text-sm text-muted-foreground">Nothing scheduled.</p>
                ) : (
                  <table className="w-full text-sm">
                    <tbody>
                      {selectedEvents.map((event, i) => (
                        <tr key={`${event.id}-${i}`} className="border-b last:border-0">
                          <td className="py-2 pr-2">
                            <div className="font-medium">{event.name}</div>
                            <div className="text-xs text-muted-foreground capitalize">
                              {event.kind} · {accountNames.get(event.account_id) ?? ""}
                            </div>
                          </td>
                          <td
                            className={cn(
                              "py-2 text-right font-semibold tabular-nums whitespace-nowrap",
                              event.amount >= 0 ? "text-emerald-600" : "text-destructive",
                            )}
                          >
                            {event.amount >= 0 ? "+" : "−"}
                            {formatCurrency(Math.abs(event.amount))}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
                {activeAccountId === ALL && data.accounts.length > 1 && (
                  <div className="mt-3 grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
                    {data.accounts.map((a) => (
                      <div key={a.id} className="rounded-md border px-2 py-1.5">
                        <div className="text-muted-foreground truncate">{a.name}</div>
                        <div
                          className={cn(
                            "font-semibold tabular-nums",
                            selected.accounts[a.id].is_low && "text-destructive",
                          )}
                        >
                          {formatCurrency(selected.accounts[a.id].balance)}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
              </CardContent>
            </Card>
          ))}

          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-base">Low-balance warnings</CardTitle>
              <p className="text-xs text-muted-foreground">
                Days below an account&apos;s threshold are highlighted, and you get a push notification
                when a balance is projected to drop below it (Settings → Notifications).
              </p>
            </CardHeader>
            <CardContent>
              {data.accounts.map((a) => (
                <ThresholdRow key={`${a.id}:${a.low_balance_threshold}`} account={a} />
              ))}
            </CardContent>
          </Card>

          <p className="text-xs text-muted-foreground">
            Recurring items are projected at their expected amount on their due dates; overdue items
            are assumed to be paid today. One-off spending and forecast &ldquo;extra expenses&rdquo;
            have no dates and are not included.
          </p>
        </>
      )}
    </div>
  );
}
