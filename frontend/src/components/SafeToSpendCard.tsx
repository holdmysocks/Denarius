import { Info, RefreshCw, ShieldCheck } from "lucide-react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { useSafeToSpend } from "@/api/planning";
import { cn, formatCurrency, formatDate } from "@/lib/utils";

/** Dashboard tile: liquid balances − fund allocations − bills due before the next income. */
export default function SafeToSpendCard() {
  const { data, isError, isFetching, refetch } = useSafeToSpend();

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
      <CardHeader className="pb-2 flex flex-row items-center justify-between space-y-0">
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
        <ShieldCheck className="h-4 w-4 text-muted-foreground" />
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
            </Link>{" "}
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
