"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { getLeaderboard, getPortfolioHistory, getTrades } from "@/lib/api";
import { useWebPubSub, type WsStatus } from "@/lib/useWebPubSub";
import type { Bot, LiveTradeMessage, PortfolioHistoryByBot, Trade } from "@/lib/types";

interface TradingFloorContextValue {
  bots: Bot[];
  trades: Trade[];
  history: PortfolioHistoryByBot;
  freshIds: Set<string>;
  loadError: boolean;
  hasLoaded: boolean;
  status: WsStatus;
  feedPage: number;
  setFeedPage: (page: number | ((prev: number) => number)) => void;
  retry: () => void;
}

const TradingFloorContext = createContext<TradingFloorContextValue | null>(null);

export function TradingFloorProvider({ children }: { children: React.ReactNode }) {
  const [bots, setBots] = useState<Bot[]>([]);
  const [trades, setTrades] = useState<Trade[]>([]);
  const [history, setHistory] = useState<PortfolioHistoryByBot>({});
  const [freshIds, setFreshIds] = useState<Set<string>>(new Set());
  const [loadError, setLoadError] = useState(false);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [feedPage, setFeedPage] = useState(0);

  const timers = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map());
  const inFlightRef = useRef(false);

  const loadAll = useCallback(async () => {
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    try {
      const [b, t, h] = await Promise.all([
        getLeaderboard(),
        getTrades(),
        getPortfolioHistory(),
      ]);
      setBots(b);
      setTrades(t);
      setHistory(h);
      setLoadError(false);
      setHasLoaded(true);
    } catch {
      setLoadError(true);
    } finally {
      inFlightRef.current = false;
    }
  }, []);

  useEffect(() => {
    loadAll();
    const iv = setInterval(loadAll, 60_000);
    return () => clearInterval(iv);
  }, [loadAll]);

  const handleLiveTrade = useCallback((trade: LiveTradeMessage) => {
    setTrades((prev) => [trade, ...prev.filter((t) => t.id !== trade.id)]);
    setFreshIds((prev) => new Set(prev).add(trade.id));
    const timer = setTimeout(() => {
      setFreshIds((prev) => {
        const next = new Set(prev);
        next.delete(trade.id);
        return next;
      });
      timers.current.delete(trade.id);
    }, 4000);
    timers.current.set(trade.id, timer);
    setTimeout(loadAll, 800);
  }, [loadAll]);

  const status = useWebPubSub(handleLiveTrade);

  useEffect(() => {
    const activeTimers = timers.current;
    return () => {
      activeTimers.forEach((t) => clearTimeout(t));
    };
  }, []);

  return (
    <TradingFloorContext.Provider
      value={{
        bots,
        trades,
        history,
        freshIds,
        loadError,
        hasLoaded,
        status,
        feedPage,
        setFeedPage,
        retry: loadAll,
      }}
    >
      {children}
    </TradingFloorContext.Provider>
  );
}

export function useTradingFloor(): TradingFloorContextValue {
  const ctx = useContext(TradingFloorContext);
  if (!ctx) {
    throw new Error("useTradingFloor must be used inside TradingFloorProvider");
  }
  return ctx;
}
