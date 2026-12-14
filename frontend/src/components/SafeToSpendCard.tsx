import { Info, RefreshCw, ShieldCheck } from "lucide-react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { useSafeToSpend } from "@/api/planning";
import { cn, formatCurrency, formatDate } from "@/lib/utils";
import { useDashboardStore } from "@/store/dashboardStore";

/** Dashboard tile: liquid balances − fund allocations [− credit cards due] − bills due before the next income. */
export default function SafeToSpendCard() {
  const includeCreditCards = useDashboardStore((s) => s.includeCreditCardsInSafeToSpend);
  const setIncludeCreditCards = useDashboardStore((s) => s.setIncludeCreditCardsInSafeToSpend);
  const { data, isError, isFetching, refetch } = useSafeToSpend(includeCreditCards);

  // A failed background refresh keeps showing the last good figure; only a
  // card with nothing to show reports the error.
  if (!data && isError) {
    return (
      <Card data-testid="safe-to-spend-error">
        <CardContent className="flex flex-wrap items-center justify-between gap-2 py-3">
          <p className="text-sm text-destructive" role="alert">
            Couldn&apos;t load safe to spend.
          </p>
          <Button variant="outline" size="sm" className="gap-1.5" disabled={isFetching} onClick={() => void refetch()}>
            <RefreshCw className={cn("h-3.5 w-3.5", isFetching && "animate-spin")} />
            Retry
          </Button>
        </CardContent>
      </Card>
    );
  }
  if (!data) return null;

  return (
    <Card data-testid="safe-to-spend">
      <CardHeader className="pb-2 flex flex-row flex-wrap items-center justify-between gap-2 space-y-0">
        <CardTitle className="text-sm font-medium text-muted-foreground flex items-center gap-1.5">
          Safe to spend
          <TooltipProvider delayDuration={0}>
            <Tooltip>
              <TooltipTrigger asChild>
                <button type="button" aria-label="How safe to spend is calculated" className="text-muted-foreground hover:text-foreground">
                  <Info className="h-3.5 w-3.5" />
                </button>
              </TooltipTrigger>
              <TooltipContent className="max-w-xs text-xs leading-relaxed">{data.formula}</TooltipContent>
            </Tooltip>
          </TooltipProvider>
        </CardTitle>
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-2">
            <label
              htmlFor="safe-to-spend-include-cards"
              className="text-xs text-muted-foreground cursor-pointer select-none"
            >
              Include credit cards due
            </label>
            <Switch
              id="safe-to-spend-include-cards"
              checked={includeCreditCards}
              onCheckedChange={setIncludeCreditCards}
            />
          </div>
          <ShieldCheck className="hidden sm:block h-4 w-4 text-muted-foreground" />
        </div>
      </CardHeader>
      <CardContent>
        <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
          <div className={cn("text-2xl font-bold tabular-nums", data.amount >= 0 ? "text-emerald-600" : "text-destructive")}>
            {formatCurrency(data.amount)}
          </div>
          <p className="text-xs text-muted-foreground tabular-nums">
            {formatCurrency(data.liquid_balance)} in accounts &minus;{" "}
            <Link to="/funds" className="underline-offset-2 hover:underline">
              {formatCurrency(data.fund_allocations)} in funds
            </Link>
            {data.include_credit_cards && (
              <>
                {" "}
                &minus;{" "}
                <Link to="/accounts" className="underline-offset-2 hover:underline">
                  {formatCurrency(data.credit_card_due)} on credit cards
                </Link>
              </>
            )}{" "}
            &minus;{" "}
            <Link to="/calendar" className="underline-offset-2 hover:underline">
              {formatCurrency(data.upcoming_bills)} in bills
            </Link>{" "}
            {data.next_income_date
              ? `due by your next income on ${formatDate(data.next_income_date)}`
              : `due by ${formatDate(data.window_end)}`}
          </p>
        </div>
      </CardContent>
    </Card>
  );
}
