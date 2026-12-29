import { forwardRef, StrictMode, type AnchorHTMLAttributes } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Link, Route, Routes, useLocation } from "react-router-dom";
import { Banner } from "@cloudflare/kumo/components/banner";
import { Sidebar } from "@cloudflare/kumo/components/sidebar";
import { TooltipProvider } from "@cloudflare/kumo/components/tooltip";
import { LinkProvider } from "@cloudflare/kumo";
import { HouseIcon, KanbanIcon, MagnifyingGlassIcon, TableIcon, WarningCircleIcon } from "@phosphor-icons/react";
import { api, type Balance as BalanceData } from "./api";
import { useApi, usd } from "./hooks";
import { Home } from "./pages/Home";
import { Search } from "./pages/Search";
import { Outreach } from "./pages/Outreach";
import { CompanyPage } from "./pages/Company";
import { Crm } from "./pages/Crm";
import "./styles.css";

const PAGES = [
  { path: "/", title: "Home", about: "How each group is doing, and who to contact next.", icon: HouseIcon },
  { path: "/search", title: "Search", about: "Find businesses, the person in charge, and their email.", icon: MagnifyingGlassIcon },
  { path: "/outreach", title: "Outreach", about: "Everyone found in a group, best fit first.", icon: TableIcon },
  { path: "/crm", title: "CRM", about: "Track each contact from first email to closed.", icon: KanbanIcon },
];
const COMPANY = { path: "", title: "Company", about: "Contacts, draft emails and your notes.", icon: TableIcon };

/** Kumo's links go through the router, so moving between pages doesn't reload the app. */
const RouterLink = forwardRef<HTMLAnchorElement, AnchorHTMLAttributes<HTMLAnchorElement> & { to?: string }>(
  ({ to, href, ...rest }, ref) => <Link ref={ref} to={to ?? href ?? "/"} {...rest} />,
);

function Balance({ data }: { data: BalanceData | null }) {
  if (!data) return null;
  if (data.error) return <span className="balance problem">treg not connected</span>;
  return (
    <span className={`balance${data.low ? " low" : ""}`} title="Prepaid treg credit left. Every search stops at its own spending cap.">
      treg balance <strong>{usd(data.balance_usd)}</strong>
    </span>
  );
}

function Shell() {
  const { pathname } = useLocation();
  const page = PAGES.find((p) => p.path === pathname) ?? COMPANY;
  const balance = useApi(api.balance, [], 60_000).data;
  return (
    <Sidebar.Provider defaultOpen defaultWidth={232} mobileBreakpoint={860} className="shell">
      <Sidebar>
        <Sidebar.Header>
          <span className="brand">
            <svg width="20" height="20" viewBox="0 0 18 18" aria-hidden="true">
              <rect x="1" y="2" width="16" height="3.4" rx="1" />
              <rect x="1" y="7.3" width="11" height="3.4" rx="1" opacity=".75" />
              <rect x="1" y="12.6" width="6" height="3.4" rx="1" opacity=".5" />
            </svg>
            Waterfall
          </span>
        </Sidebar.Header>
        <Sidebar.Content>
          <Sidebar.Group>
            <Sidebar.Menu>
              {PAGES.map((p) => (
                <Sidebar.MenuButton key={p.path} icon={p.icon} href={p.path} active={p.path === pathname} tooltip={p.title}>
                  {p.title}
                </Sidebar.MenuButton>
              ))}
            </Sidebar.Menu>
          </Sidebar.Group>
        </Sidebar.Content>
      </Sidebar>
      <div className="main">
        <header className="topbar">
          <span className="menu-trigger"><Sidebar.Trigger aria-label="Open menu" /></span>
          <div className="topbar-text">
            <h1>{page.title}</h1>
            <p className="muted">{page.about}</p>
          </div>
          <Balance data={balance} />
        </header>
        <main className="page">
          {balance?.error && (
            <Banner variant="error" icon={<WarningCircleIcon weight="fill" />} title="Searches can't run until treg is reconnected" description={balance.error} />
          )}
          <Routes>
            <Route path="/" element={<Home />} />
            <Route path="/search" element={<Search />} />
            <Route path="/outreach" element={<Outreach />} />
            <Route path="/companies/:id" element={<CompanyPage />} />
            <Route path="/crm" element={<Crm />} />
          </Routes>
        </main>
      </div>
    </Sidebar.Provider>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <LinkProvider component={RouterLink}>
        <TooltipProvider>
          <Shell />
        </TooltipProvider>
      </LinkProvider>
    </BrowserRouter>
  </StrictMode>,
);
