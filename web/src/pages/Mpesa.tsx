import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Page } from "../lib/api";
import { useAuth } from "../lib/auth";
import { dateShort, kes } from "../lib/format";
import type { Invoice } from "../lib/types";
import { Icon, StatusTag } from "../components/ui";
import { Hero, Pill, SectionHead, Tile, useL, useNotice } from "../components/kit";
import { ProWallet } from "./Pro";

const isDemo = () => import.meta.env.VITE_DEMO === "1";
interface PaymentDestination { id: number; method: "mpesa_till" | "mpesa_paybill" | "bank"; label: string; account_name: string; account_reference: string; paybill_account: string; bank_name: string; phone_number: string; instructions: string; is_primary: boolean; }
interface Summary { payment_destinations?: PaymentDestination[]; unit: string; due_in_days: number | null; due_day: string | number; total: string; items: [string, string][]; invoices?: { id: number }[]; payment_mode?: string; payment_instructions?: string | null; early_bird?: string; caretaker?: { name: string; office: string } | null; history: { title: string; ref: string; amount: string; note: string; date: string }[] }

export default function Mpesa() {
  const { user } = useAuth();
  const L = useL();
  if (user?.role === "provider") return <div className="wrap page app"><h1 className="page-title">M-Pesa</h1><div className="stack"><ProWallet /></div></div>;
  if (user?.role === "admin" || user?.role === "staff") return <div className="wrap page app"><h1 className="page-title">M-Pesa</h1><div className="stack"><Hero><h2 className="h3">{L("County escrow and payouts", "Escrow ya kaunti na malipo")}</h2><p className="muted" style={{ margin: "6px 0 14px" }}>{L("Batch payouts and the escrow vault are on the admin dashboard.", "Malipo ya kikundi na escrow yako kwenye dashibodi ya msimamizi.")}</p><Link className="btn btn-mango" to="/admin">{L("Open admin dashboard", "Fungua dashibodi")}</Link></Hero></div></div>;
  return user?.role === "tenant" ? <TenantMpesa /> : <LandlordMpesa />;
}

function useInvoices() { return useQuery({ queryKey: ["invoices"], queryFn: () => api<Page<Invoice>>("/invoices/") }); }

function TenantMpesa() {
  const L = useL();
  const inv = useInvoices();
  const sum = useQuery({ queryKey: ["mpesa-summary"], queryFn: () => api<Summary>("/mpesa/summary/"), retry: false });
  const n = useNotice();
  const rows = inv.data?.results ?? [];
  const owed = rows.reduce((total, invoice) => total + Number(invoice.balance), 0);
  const total = sum.data ? Number(sum.data.total) : owed;
  const demoPay = () => n.show(L(
    "Demo only: a sample M-Pesa prompt would be shown here. No real payment is made.",
    "Majaribio pekee: ombi la mfano la M-Pesa lingeonyeshwa hapa. Hakuna malipo halisi."
  ));
  const soon = () => n.show(L("This is coming soon.", "Hii inakuja hivi karibuni."));
  return (
    <div className="wrap page app">
      <p className="small muted">{L("Tenancy payments", "Malipo ya upangaji")}</p>
      <h1 className="page-title">M-Pesa Hub</h1>
      <div className="stack">
        <Hero aria-label={L("Outstanding balance", "Salio linalodaiwa")}>
          <div className="row between wrapx"><p className="small">{sum.data?.unit ?? L("Your home", "Nyumba yako")}</p>{sum.data && sum.data.due_in_days !== null && <Pill tone="mango" icon="clock">{L(`Due in ${sum.data.due_in_days} days (${sum.data.due_day})`, `Siku ${sum.data.due_in_days} zimebaki (${sum.data.due_day})`)}</Pill>}</div>
          <p className="small muted" style={{ marginTop: 12 }}>{L("Total outstanding balance", "Jumla ya deni")}</p>
          <p className="big-n"><small className="mango">KES</small>{total.toLocaleString("en-KE")}</p>
          {sum.data && <div className="cols">{sum.data.items.map(([label, value]) => <div key={label}><small>{label}</small><strong>{kes(value)}</strong></div>)}</div>}
          {isDemo() ? (
            <button type="button" className="btn btn-mango" onClick={demoPay} disabled={total <= 0} style={{ marginTop: 14 }}>
              <Icon name="wallet" />{L("Demo M-Pesa prompt", "Jaribu ombi la M-Pesa")}
            </button>
          ) : (
            {sum.data?.payment_destinations?.length ? <div className="stack" style={{ marginTop: 14 }}>
              <p className="small">{L("Verified landlord payment destinations. Pay directly to the landlord and keep your M-Pesa or bank receipt.", "Njia za malipo za mwenye nyumba zilizothibitishwa. Lipa moja kwa moja na uhifadhi risiti ya M-Pesa au benki.")}</p>
              {sum.data.payment_destinations.map((destination) => <div key={destination.id} className="card stack" style={{ ["--gap" as string]: "6px" }}>
                <div className="row between"><strong>{destination.label}</strong>{destination.is_primary && <Pill tone="mint">{L("Primary", "Kuu")}</Pill>}</div>
                <p className="small muted">{destination.account_name}</p>
                {destination.method === "mpesa_till" ? <p><strong>{L("Till number", "Nambari ya Till")}: {destination.account_reference}</strong></p> : destination.method === "mpesa_paybill" ? <><p><strong>{L("Paybill", "Paybill")}: {destination.account_reference}</strong></p><p><strong>{L("Account", "Akaunti")}: {destination.paybill_account}</strong></p></> : <><p><strong>{destination.bank_name}</strong></p><p><strong>{L("Account number", "Nambari ya akaunti")}: {destination.account_reference}</strong></p></>}
                {destination.phone_number && <p className="small">{destination.phone_number}</p>}
                {destination.instructions && <p className="small muted">{destination.instructions}</p>}
              </div>)}
            </div> : <div className="notice" role="status" style={{ marginTop: 14 }}>
              <Icon name="info" />
              <span>{L(
                "Rent and deposits are paid directly to your landlord. Verified payment details have not been added yet; contact your landlord to confirm their official Till, Paybill or bank details before paying.",
                "Kodi na amana hulipwa moja kwa moja kwa mwenye nyumba. Maelezo ya malipo yaliyothibitishwa bado hayajawekwa; wasiliana na mwenye nyumba kuthibitisha Till, Paybill au akaunti rasmi kabla ya kulipa."
              )}</span>
            </div>}
          )}
        </Hero>
        {n.node}
        <SectionHead title={L("Instant utilities", "Huduma papo hapo")} />
        <div className="tiles"><Tile onClick={soon} icon="bolt" label="KPLC Power" sub={L("Prepaid meter", "Mita ya token")} /><Tile onClick={soon} icon="drop" label={L("Water", "Maji")} sub={L("Water company", "Kampuni ya maji")} /><Tile onClick={soon} icon="users" label={L("Split rent", "Gawa kodi")} sub={L("Roommates", "Wenzako")} /></div>
        <section className="card stack"><h2 className="h3">{L("Official tenancy statements", "Taarifa rasmi za upangaji")}</h2><p className="muted">{L("Downloadable statements for your rent records and employer house allowance.", "Taarifa za kupakua kwa rekodi za kodi na posho ya nyumba.")}</p>
          <div className="row wrapx"><button type="button" className="btn btn-ghost btn-sm" onClick={soon}><Icon name="download" size={16} />{L("Download ledger", "Pakua daftari")}</button><button type="button" className="btn btn-ghost btn-sm" onClick={soon}><Icon name="check" size={16} />{L("Proof of address", "Uthibitisho wa makazi")}</button></div></section>
        <SectionHead title={L("Rent invoices & payment history", "Ankara za kodi na historia ya malipo")} />
        <ul className="stack" style={{ listStyle: "none", padding: 0 }}>
          {rows.map((invoice) => <li key={`i${invoice.id}`} className="rowcard"><span className="tile-ico sm"><Icon name="building" size={20} /></span><div className="grow"><p><strong>{L("Rent", "Kodi")} {invoice.period.slice(0, 7)}</strong></p><p className="muted small">{L("Due", "Tarehe")} {dateShort(invoice.due_date)}</p></div><div style={{ textAlign: "right" }}><p><strong>{kes(invoice.amount)}</strong></p><StatusTag status={invoice.status} /></div></li>)}
          {sum.data?.history.map((item) => <li key={item.ref} className="rowcard"><span className="tile-ico sm"><Icon name="file" size={20} /></span><div className="grow"><p><strong>{item.title}</strong></p><p className="muted small">{L("Reference", "Nambari")} {item.ref} · {item.note}</p></div><div style={{ textAlign: "right" }}><p><strong>{kes(item.amount)}</strong></p><p className="muted small">{dateShort(item.date)}</p></div></li>)}
        </ul>
        {sum.data?.caretaker && <Link to="/chat" className="rowcard" style={{ textDecoration: "none", color: "inherit" }}><span className="avatar" style={{ width: 44, height: 44 }}>{sum.data.caretaker.name[5] ?? "C"}</span><div className="grow"><p><strong>{L("Caretaker", "Mlinzi")}: {sum.data.caretaker.name}</strong></p><p className="muted small">{sum.data.caretaker.office}</p></div><Icon name="chat" size={20} /></Link>}
      </div>
    </div>
  );
}

export function usePayout() {
  const L = useL();
  const qc = useQueryClient();
  const wallet = useQuery({ queryKey: ["wallet"], queryFn: () => api<{ balance: string }>("/wallet/"), retry: false });
  const n = useNotice();
  const balance = Math.floor(Number(wallet.data?.balance ?? 0));
  const withdraw = async () => {
    if (isDemo()) { n.show(L("Demo: your payout request was sent to M-Pesa.", "Majaribio: ombi lako la malipo limetumwa M-Pesa.")); return; }
    try { await api("/wallet/payouts/", { method: "POST", body: { amount: balance } }); n.show(L("Payout requested. It is sent to your phone in the next batch.", "Ombi la malipo limetumwa. Litatumwa kwa simu yako kwenye kundi lijalo.")); qc.invalidateQueries({ queryKey: ["wallet"] }); }
    catch (e) { n.show(e instanceof Error ? e.message : L("Could not request the payout.", "Imeshindwa kuomba malipo.")); }
  };
  return { balance, hasWallet: !!wallet.data, withdraw, node: n.node };
}

function LandlordMpesa() {
  const L = useL();
  const po = usePayout();
  const inv = useInvoices();
  const n = useNotice();
  const rows = inv.data?.results ?? [];
  const paid = rows.reduce((s, i) => s + Number(i.paid_amount), 0);
  const owed = rows.reduce((s, i) => s + Number(i.balance), 0);
  return (
    <div className="wrap page app">
      <h1 className="page-title">M-Pesa</h1>
      <div className="stack">
        <Hero><p className="small muted">{L("Rent collected this month", "Kodi iliyokusanywa mwezi huu")}</p><p className="big-n"><small className="mango">KES</small>{paid.toLocaleString("en-KE")}</p>
          <div className="cols"><div><small>{L("Still to collect", "Bado kukusanywa")}</small><strong>{kes(owed)}</strong></div><div><small>{L("Invoices", "Ankara")}</small><strong>{rows.length}</strong></div></div>
          <button type="button" className="btn btn-mango" style={{ marginTop: 14 }} onClick={po.withdraw} disabled={!isDemo() && po.balance < 100}><Icon name="wallet" />{L("Withdraw wallet balance", "Toa salio la pochi")}{po.hasWallet ? ` (KES ${po.balance.toLocaleString("en-KE")})` : ""}</button>
        </Hero>
        {po.node}{n.node}
        <SectionHead title={L("Recent rent", "Kodi ya hivi karibuni")} action={<Link to="/manage/rent">{L("All rent", "Zote")}</Link>} />
        <ul className="stack" style={{ listStyle: "none", padding: 0 }}>{rows.map((i) => <li key={i.id} className="rowcard"><div className="grow"><p><strong>{i.tenant_name}</strong> · {i.unit_label}</p><p className="muted small">{L("Due", "Tarehe")} {dateShort(i.due_date)}</p></div><div style={{ textAlign: "right" }}><p><strong>{kes(i.amount)}</strong></p><StatusTag status={i.status} /></div></li>)}</ul>
      </div>
    </div>
  );
}
