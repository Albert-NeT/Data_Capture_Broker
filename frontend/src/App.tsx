import { useEffect, useState } from "react";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { AppLayout, LiveEvent } from "./components/AppLayout";
import { OverviewPage } from "./pages/OverviewPage";
import { BroksumPage } from "./pages/BroksumPage";
import { OrderbookPage } from "./pages/OrderbookPage";
import { RunningTradePage } from "./pages/RunningTradePage";
import { WorkersPage } from "./pages/WorkersPage";
import { SettingsPage } from "./pages/SettingsPage";

export default function App() {
  const [wsConnected, setWsConnected] = useState(false);
  const [liveEvents, setLiveEvents] = useState<LiveEvent[]>([]);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let unmounted = false;

    const connect = () => {
      if (unmounted) return;
      const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
      ws = new WebSocket(`${proto}//${window.location.host}/ws/live`);

      ws.onopen = () => setWsConnected(true);
      ws.onmessage = (evt) => {
        try {
          const parsed = JSON.parse(evt.data);
          if (parsed.type === "BACKLOG" && Array.isArray(parsed.events)) {
            setLiveEvents(parsed.events);
          } else if (parsed.timestamp && parsed.message) {
            setLiveEvents((prev) => [parsed as LiveEvent, ...prev].slice(0, 40));
          }
        } catch {
          // ignore malformed event
        }
      };
      ws.onclose = () => {
        setWsConnected(false);
        if (!unmounted) {
          reconnectTimer = window.setTimeout(connect, 4000);
        }
      };
      ws.onerror = () => ws?.close();
    };

    connect();
    return () => {
      unmounted = true;
      if (reconnectTimer) window.clearTimeout(reconnectTimer);
      ws?.close();
    };
  }, []);

  return (
    <BrowserRouter>
      <AppLayout wsConnected={wsConnected}>
        <Routes>
          <Route path="/" element={<OverviewPage liveEvents={liveEvents} />} />
          <Route path="/broksum" element={<BroksumPage />} />
          <Route path="/orderbook" element={<OrderbookPage />} />
          <Route path="/running-trade" element={<RunningTradePage />} />
          <Route path="/workers" element={<WorkersPage />} />
          <Route path="/settings" element={<SettingsPage />} />
        </Routes>
      </AppLayout>
    </BrowserRouter>
  );
}
