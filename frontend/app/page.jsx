import Dashboard from "./dashboard";

export default function Page() {
  return <Dashboard dashboardName={process.env.NEXT_PUBLIC_DASHBOARD_NAME || "Pitwall"} />;
}
