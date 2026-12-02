import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, type Page } from "../lib/api";
import { dateShort, kes, monthLabel } from "../lib/format";
import { Link } from "react-router-dom";
import { useI18n } from "../lib/i18n";
import { useAuth } from "../lib/auth";
import { Avatar, Hero, Pill, Progress, SectionHead, Tile, useL, useNotice } from "../components/kit";
import type { Dashboard, Invoice, Lease, Repair, Unit, Vendor } from "../lib/types";
import { Async } from "../components/data";
import { FormError, Icon, ListSkeleton, Loading, SelectField, Skeleton, StatSkeleton, StatusTag, TextField } from "../components/ui";

const Stat = ({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: "danger" }) => (
  <div className="card stat"><p className="muted">{label}</p><p className={`stat-n ${tone === "danger" ? "danger" : ""}`}>{value}</p>{sub && <p className="muted">{sub}</p>}</div>
);

interface RentalApplicationItem { id: number; property_name: string; unit_label: string; applicant_name: string; applicant_phone: string; employment_status: string; monthly_income: string | null; occupants: number; move_in_date: string; status: string; }
interface Queue { viewings: { id: number; name: string; note: string; budget: string; when: string }[]; applications: { id: number; name: string; note: string; detail: string }[] }
export function Overview() {
  const L = useL();
  const { user } = useAuth();
  const qc = useQueryClient();
  const d = useQuery({ queryKey: ["dash"], queryFn: () => api<Dashboard>("/dashboard/landlord/") });
  const mine = useQuery({ queryKey: ["my-units"], queryFn: () => api<Page<Unit>>("/units/", { query: { scope: "mine" } }) });
  const n = useNotice();
  const queue = useQuery({ queryKey: ["queue"], queryFn: () => api<Queue>("/landlord/queue/"), retry: false });
  const applications = useQuery({
    queryKey: ["rental-applications"],
    queryFn: () => api<Page<RentalApplicationItem>>("/applications/"),
    enabled: !!user && ["landlord", "agent", "admin", "staff"].includes(user.role),
  });
  const reviewApplication = useMutation({
    mutationFn: ({ id, status }: { id: number; status: "under_review" | "approved" | "rejected" }) =>
      api("/applications/" + id + "/review/", { method: "POST", body: { status } }),
    onSuccess: (_data, variables) => {
      qc.invalidateQueries({ queryKey: ["rental-applications"] });
      qc.invalidateQueries({ queryKey: ["my-units"] });
      qc.invalidateQueries({ queryKey: ["dash"] });
      n.show(variables.status === "approved" ? L("Application approved and unit reserved for 48 hours.", "Ombi limeidhinishwa na nyumba imehifadhiwa kwa saa 48.") : L("Application status updated.", "Hali ya ombi imesasishwa."));
    },
  });
  const reps = useQuery({ queryKey: ["repairs"], queryFn: () => api<Page<Repair>>("/repairs/") });
  const remind = useMutation({ mutationFn: () => api<{ sent: number }>("/invoices/remind-overdue/", { method: "POST" }), onSuccess: () => qc.invalidateQueries({ queryKey: ["dash"] }) });
  const gen = useMutation({ mutationFn: () => api<{ created: number }>("/invoices/generate/", { method: "POST", body: {} }), onSuccess: () => qc.invalidateQueries() });
  const units = mine.data?.results ?? [];
  const byProp = Object.entries(units.reduce<Record<string, { occ: number; all: number }>>((a, u) => { const k = u.property_name; a[k] ??= { occ: 0, all: 0 }; a[k].all += 1; if (u.status === "occupied") a[k].occ += 1; return a; }, {}));
  const open = (reps.data?.results ?? []).filter((r) => r.status !== "done" && r.status !== "closed");
  return (
    <div className="wrap page app"><h1 className="page-title">{L("Landlord workspace", "Nafasi ya mwenye nyumba")}</h1>
      <Async q={d} skeleton={<StatSkeleton />}>{(x) => {
        const collected = Number(x.rent_collected), due = Number(x.rent_due);
        const pct = due > 0 ? (collected / due) * 100 : 0;
        return (
          <div className="stack">
            <p className="strip"><Icon name="building" size={18} /><span className="grow">{L("All properties", "Mali zote")} · {x.occupancy.total} {L("units", "nyumba")}</span><Pill tone="mint">{Math.round(pct)}% {L("collected", "imekusanywa")}</Pill></p>
            <Hero aria-label={L("Rent this month", "Kodi ya mwezi huu")}>
              <p className="small muted">{L("CURRENT MONTH REVENUE", "MAPATO YA MWEZI HUU")}</p>
              <p className="big-n"><small className="mango">KES</small>{collected.toLocaleString("en-KE")}</p>
              <p className="small muted" style={{ margin: "6px 0 8px" }}>{L("of", "kati ya")} {kes(x.rent_due)} {L("due", "inayodaiwa")}</p>
              <Progress value={pct} label={L("Rent collected", "Kodi iliyokusanywa")} />
              <div className="stat-row"><div><strong>{x.occupancy.occupied}</strong><small>{L("Occupied", "Zimejaa")}</small></div><div><strong>{x.occupancy.total - x.occupancy.occupied}</strong><small>{L("Vacant", "Wazi")}</small></div><div><strong>{x.arrears.tenants}</strong><small>{L("Overdue", "Zimechelewa")}</small></div></div>
              <button type="button" className="btn btn-mango" style={{ marginTop: 14 }} onClick={() => remind.mutate()} disabled={remind.isPending}><Icon name="chat" />{L("Send M-Pesa rent reminder SMS", "Tuma SMS ya kikumbusho cha kodi")} ({x.arrears.tenants})</button>
              <Link className="btn btn-dark" to="/mpesa"><Icon name="wallet" />{L("Wallet activity (services)", "Historia ya pochi")}</Link>
              <p role="status" aria-live="polite" className="small muted">{remind.data && L(`${remind.data.sent} reminders sent.`, `Vikumbusho ${remind.data.sent} vimetumwa.`)}{gen.data && L(` ${gen.data.created} invoices created.`, ` Ankara ${gen.data.created} zimeundwa.`)}</p>
            </Hero>
            <SectionHead title={L("Management tools", "Zana za usimamizi")} />
            <div className="tiles four">
              <Tile to="/manage/properties/new" icon="plus" label={L("Add unit or listing", "Ongeza nyumba")} />
              <Tile to="/manage/tenants" icon="users" label={L("Tenant directory", "Wapangaji")} />
              <Tile to="/manage/repairs" icon="wrench" label={L("Log ticket", "Tiketi")} />
              <Tile to="/manage/rent" icon="file" label={L("Rent and tax", "Kodi na ushuru")} />
            </div>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => gen.mutate()} disabled={gen.isPending}>{L("Create this month's invoices", "Unda ankara za mwezi huu")}</button>
            <section className="card stack" aria-labelledby="occ"><div className="row between"><div><h2 id="occ" className="h3">{L("Occupancy overview", "Hali ya nyumba")}</h2><p className="muted small">{x.occupancy.occupied} {L("of", "kati ya")} {x.occupancy.total} {L("units occupied", "zimejaa")}</p></div><strong className="h3" style={{ color: "var(--accent)" }}>{x.occupancy.percent}%</strong></div>
              <Progress value={x.occupancy.percent} label={L("Occupancy", "Hali ya nyumba")} />
              {byProp.length > 0 && <ul className="chips-row">{byProp.map(([name, v]) => <li key={name}><Pill tone={v.occ === v.all ? "purple" : "mango"}>{name} ({v.occ}/{v.all})</Pill></li>)}</ul>}
              <Link to="/manage/properties" className="link-btn">{L("Manage properties", "Simamia mali")}</Link></section>
            <SectionHead title={L("Urgent actions", "Vitendo vya haraka")} action={<span className="pill pill-mango">{x.attention.length + (queue.data ? queue.data.viewings.length + queue.data.applications.length : 0) + (applications.data?.results.filter((a) => ["submitted", "under_review"].includes(a.status)).length ?? 0)}</span>} />
            <ul className="stack" style={{ listStyle: "none", padding: 0 }}>
              {queue.data?.viewings.map((v) => <li key={`v${v.id}`} className="card stack" style={{ ["--gap" as string]: "8px" }}><div className="row between"><Pill tone="mint" icon="clock">{L("Viewing request", "Ombi la ziara")}</Pill><span className="small">{v.when}</span></div><div className="row"><Avatar name={v.name} size={48} /><div><strong>{v.name}</strong><p className="muted small">{v.note}</p><Pill tone="purple">{L("Budget", "Bajeti")}: KES {Number(v.budget).toLocaleString("en-KE")}</Pill></div></div>
                <div className="row"><Link className="btn btn-ghost btn-sm grow" to="/chat">{L("Message", "Ujumbe")}</Link><button type="button" className="btn btn-mango btn-sm grow" onClick={() => n.show(L("Viewing approved.", "Ziara imeidhinishwa."))}>{L("Approve viewing", "Idhinisha ziara")}</button></div></li>)}

              {applications.data?.results.filter((a) => ["submitted", "under_review"].includes(a.status)).map((a) => <li key={"rental-app-" + a.id} className="card stack" style={{ ["--gap" as string]: "8px" }}>
                <div className="row between"><Pill tone="mint" icon="file">{L("Rental application", "Ombi la upangaji")}</Pill><Pill tone={a.status === "under_review" ? "mango" : "purple"}>{a.status.replace("_", " ")}</Pill></div>
                <div><strong>{a.applicant_name}</strong><p className="muted small">{a.property_name} · {a.unit_label}</p><p className="muted small">{a.applicant_phone} · {a.employment_status || L("Employment not stated", "Ajira haijaelezwa")} · {a.occupants} {L("occupants", "wakazi")}</p><p className="small">{L("Move in", "Kuhamia")}: {dateShort(a.move_in_date)} · {a.monthly_income ? kes(a.monthly_income) + " / month" : L("Income not stated", "Mapato hayajaelezwa")}</p></div>
                <div className="row wrapx"><button type="button" className="btn btn-ghost btn-sm" disabled={reviewApplication.isPending || a.status === "under_review"} onClick={() => reviewApplication.mutate({ id: a.id, status: "under_review" })}>{L("Mark reviewing", "Weka inakaguliwa")}</button><button type="button" className="btn btn-mango btn-sm" disabled={reviewApplication.isPending} onClick={() => reviewApplication.mutate({ id: a.id, status: "approved" })}>{L("Approve & reserve", "Idhinisha na hifadhi")}</button><button type="button" className="btn btn-ghost btn-sm" disabled={reviewApplication.isPending} onClick={() => reviewApplication.mutate({ id: a.id, status: "rejected" })}>{L("Decline", "Kataa")}</button></div>
              </li>)}
              {reviewApplication.error && <li className="notice" role="alert">{reviewApplication.error instanceof Error ? reviewApplication.error.message : L("Could not update application.", "Haikuwezekana kusasisha ombi.")}</li>}
              {queue.data?.applications.map((a) => <li key={`a${a.id}`} className="card stack" style={{ ["--gap" as string]: "8px" }}><div className="row between"><Pill tone="mint" icon="file">{L("Lease application", "Ombi la kupanga")}</Pill><Pill tone="mango">{L("Pending approval", "Inasubiri")}</Pill></div><div><strong>{a.name}</strong><p className="muted small">{a.note}. {a.detail}</p></div><Link className="btn btn-sm" to="/chat">{L("Review and generate digital lease", "Kagua na uunde mkataba")}</Link></li>)}
              {x.attention.map((a, i) => <li key={i} className="card row between"><div><p><strong>{a.title}</strong></p><p className="muted small">{a.detail}</p></div>{a.type === "rent_overdue" ? <StatusTag status="overdue" /> : a.type === "lease_ending" ? <StatusTag status="scheduled" /> : <StatusTag status="open" />}</li>)}
            </ul>
            {n.node}
            {open.length > 0 && <><SectionHead title={L("Active maintenance", "Matengenezo yanayoendelea")} action={<span className="small muted">{open.length} {L("in progress", "yanaendelea")}</span>} />
              <ul className="stack" style={{ listStyle: "none", padding: 0 }}>{open.slice(0, 2).map((r) => <li key={r.id} className="card row between"><div><Pill tone={r.priority === "high" ? "danger" : "mint"}>{r.priority}</Pill><p style={{ marginTop: 6 }}><strong>{r.title}</strong></p><p className="muted small">{r.unit_label}, {r.property_name}</p></div><StatusTag status={r.status} /></li>)}</ul></>}
            <p className="strip"><Icon name="shield" size={18} /><span className="grow small">{L("Tenants pay rent and deposits directly to you. Record confirmed payments in Makao; the platform does not collect or hold rent.", "Amana na risiti za M-Pesa zinarekodiwa kwenye Makao kwa wewe na wapangaji wako.")}</span></p>
            {user?.landlord_verified === false && <p className="notice" role="note"><Icon name="alert" />{L("Your account is waiting for admin verification before listings go public.", "Akaunti yako inasubiri uthibitisho wa msimamizi kabla matangazo hayajaonekana.")}</p>}
          </div>); }}</Async></div>
  );
}


interface PaymentDestinationItem { id: number; method: string; label: string; account_name: string; account_reference: string; paybill_account: string; bank_name: string; phone_number: string; instructions: string; is_primary: boolean; is_active: boolean; is_verified: boolean; }
function PaymentDestinations() {
  const L = useL();
  const qc = useQueryClient();
  const [form, setForm] = useState({ method: "mpesa_till", label: "", account_name: "", account_reference: "", paybill_account: "", bank_name: "", phone_number: "", instructions: "", is_primary: true });
  const list = useQuery({ queryKey: ["payment-destinations"], queryFn: () => api<Page<PaymentDestinationItem>>("/payment-destinations/") });
  const create = useMutation({
    mutationFn: () => api("/payment-destinations/", { method: "POST", body: form }),
    onSuccess: () => { setForm({ ...form, label: "", account_reference: "", paybill_account: "", bank_name: "", phone_number: "", instructions: "" }); qc.invalidateQueries({ queryKey: ["payment-destinations"] }); },
  });
  const deactivate = useMutation({
    mutationFn: (id: number) => api("/payment-destinations/" + id + "/", { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["payment-destinations"] }),
  });
  const err = create.error instanceof ApiError ? create.error : undefined;
  const on = (key: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value });
  return <section className="card stack" aria-labelledby="payment-destinations">
    <div><h2 id="payment-destinations" className="h3">{L("Your rent payment details", "Maelezo yako ya malipo ya kodi")}</h2><p className="muted small">{L("Add your own Till, Paybill or bank account. Tenants only see destinations after an administrator verifies them.", "Ongeza Till, Paybill au akaunti yako ya benki. Wapangaji wataona maelezo baada ya msimamizi kuyathibitisha.")}</p></div>
    {list.data?.results.filter((d) => d.is_active).map((d) => <div key={d.id} className="row between wrapx">
      <div className="grow"><strong>{d.label}</strong><p className="small muted">{d.method.replace("_", " ")} · {d.account_name} · {d.account_reference}</p></div>
      <Pill tone={d.is_verified ? "mint" : "mango"}>{d.is_verified ? L("Verified", "Imethibitishwa") : L("Awaiting verification", "Inasubiri uthibitisho")}</Pill>
      <button type="button" className="btn btn-ghost btn-sm" disabled={deactivate.isPending} onClick={() => deactivate.mutate(d.id)}>{L("Deactivate", "Zima")}</button>
    </div>)}
    <form className="stack" onSubmit={(e) => { e.preventDefault(); create.mutate(); }} noValidate>
      <SelectField label={L("Payment method", "Njia ya malipo")} value={form.method} onChange={on("method")}>
        <option value="mpesa_till">M-Pesa Till</option><option value="mpesa_paybill">M-Pesa Paybill</option><option value="bank">Bank transfer</option>
      </SelectField>
      <div className="two"><TextField label={L("Label", "Jina la njia")} required value={form.label} onChange={on("label")} error={err?.fields.label} /><TextField label={L("Account name", "Jina la akaunti")} required value={form.account_name} onChange={on("account_name")} error={err?.fields.account_name} /></div>
      <TextField label={form.method === "mpesa_till" ? L("Till number", "Nambari ya Till") : form.method === "mpesa_paybill" ? L("Paybill number", "Nambari ya Paybill") : L("Bank account number", "Nambari ya akaunti ya benki")} required value={form.account_reference} onChange={on("account_reference")} error={err?.fields.account_reference} />
      {form.method === "mpesa_paybill" && <TextField label={L("Paybill account/reference", "Akaunti/rejea ya Paybill")} required value={form.paybill_account} onChange={on("paybill_account")} error={err?.fields.paybill_account} />}
      {form.method === "bank" && <TextField label={L("Bank name", "Jina la benki")} required value={form.bank_name} onChange={on("bank_name")} error={err?.fields.bank_name} />}
      <TextField label={L("Contact phone (optional)", "Simu ya mawasiliano (si lazima)")} type="tel" value={form.phone_number} onChange={on("phone_number")} error={err?.fields.phone_number} />
      <TextField label={L("Payment instructions (optional)", "Maelekezo ya malipo (si lazima)")} value={form.instructions} onChange={on("instructions")} error={err?.fields.instructions} />
      <label className="row small"><input type="checkbox" checked={form.is_primary} onChange={(e) => setForm({ ...form, is_primary: e.target.checked })} />{L("Make this my primary payment destination", "Weka hii kama njia yangu kuu ya malipo")}</label>
      {err && <FormError message={err.message} />}
      <button className="btn btn-sm" type="submit" disabled={create.isPending || !form.label || !form.account_name || !form.account_reference}>{L("Save payment details", "Hifadhi maelezo ya malipo")}</button>
    </form>
  </section>;
}

export function Rent() {
  const { t, lang } = useI18n();
  const qc = useQueryClient();
  const inv = useQuery({ queryKey: ["invoices"], queryFn: () => api<Page<Invoice>>("/invoices/") });
  const [open, setOpen] = useState<number | null>(null);
  const [f, setF] = useState({ amount: "", method: "mpesa", reference: "", paid_on: new Date().toISOString().slice(0, 10) });
  const pay = useMutation({ mutationFn: (id: number) => api(`/invoices/${id}/payments/`, { method: "POST", body: f }), onSuccess: () => { setOpen(null); setF({ ...f, amount: "", reference: "" }); qc.invalidateQueries(); } });
  const err = pay.error instanceof ApiError ? pay.error : undefined;
  const submit = (id: number) => (e: FormEvent) => { e.preventDefault(); pay.mutate(id); };
  return (
    <div className="wrap page stack"><h1 className="page-title">{t("mg.invoices")}</h1><PaymentDestinations />
      <Async q={inv} skeleton={<ListSkeleton card={false} n={5} />} isEmpty={(d) => d.results.length === 0}>{(d) => (
        <ul className="stack" style={{ listStyle: "none", padding: 0, marginTop: 20 }}>{d.results.map((i) => (
          <li key={i.id} className="card">
            <div className="row between wrapx"><div><p><strong>{i.tenant_name}</strong> · {i.unit_label}</p><p className="muted">{monthLabel(i.period, lang)} · {dateShort(i.due_date, lang)}</p></div>
              <div className="row" style={{ gap: 12 }}><div style={{ textAlign: "right" }}><p><strong>{kes(i.amount)}</strong></p>{Number(i.balance) > 0 && Number(i.balance) < Number(i.amount) && <p className="muted">{kes(i.balance)}</p>}</div><StatusTag status={i.status} /></div></div>
            {i.status !== "paid" && (open === i.id ? (
              <form onSubmit={submit(i.id)} className="stack" style={{ marginTop: 14 }} noValidate>
                <div className="two"><TextField label={t("mg.amount")} type="number" required inputMode="numeric" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} error={err?.fields.amount} />
                  <SelectField label={t("mg.method")} value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })}><option value="mpesa">M-Pesa</option><option value="cash">Cash</option><option value="bank">Bank</option></SelectField></div>
                {f.method === "mpesa" && <TextField label={t("mg.reference")} required value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} error={err?.fields.reference} />}
                <TextField label={t("mg.paidOn")} type="date" required value={f.paid_on} onChange={(e) => setF({ ...f, paid_on: e.target.value })} error={err?.fields.paid_on} />
                <FormError message={err && !Object.keys(err.fields).length ? err.message : undefined} />
                <div className="row" style={{ gap: 10 }}><button className="btn btn-sm" type="submit" disabled={pay.isPending}>{t("mg.record")}</button><button className="btn btn-ghost btn-sm" type="button" onClick={() => setOpen(null)}>{t("common.cancel")}</button></div>
              </form>) : <button type="button" className="btn btn-ghost btn-sm" style={{ marginTop: 12 }} onClick={() => { setOpen(i.id); setF({ ...f, amount: String(Math.round(Number(i.balance))) }); }}>{t("mg.record")}</button>)}
          </li>))}</ul>)}</Async></div>
  );
}

export function Tenants() {
  const { t, lang } = useI18n();
  const qc = useQueryClient();
  const leases = useQuery({ queryKey: ["leases"], queryFn: () => api<Page<Lease>>("/leases/") });
  const units = useQuery({ queryKey: ["myunits"], queryFn: () => api<Page<Unit>>("/units/", { query: { scope: "mine" } }) });
  const [show, setShow] = useState(false);
  const [f, setF] = useState({ unit: "", tenant_name: "", tenant_phone: "", start_date: "", end_date: "", rent_amount: "" });
  const add = useMutation({ mutationFn: () => api("/leases/", { method: "POST", body: { ...f, unit: Number(f.unit), rent_due_day: 1, deposit_amount: 0 } }), onSuccess: () => { setShow(false); qc.invalidateQueries(); } });
  const err = add.error instanceof ApiError ? add.error : undefined;
  const on = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  return (
    <div className="wrap page"><div className="row between wrapx"><h1 className="page-title">{t("mg.tenants")}</h1><button type="button" className="btn" aria-expanded={show} onClick={() => setShow(!show)}>{t("mg.addTenant")}</button></div>
      {show && <form className="card stack" style={{ margin: "20px 0" }} noValidate onSubmit={(e) => { e.preventDefault(); add.mutate(); }}>
        <SelectField label={t("mg.unit")} required value={f.unit} onChange={on("unit")} error={err?.fields.unit}><option value="">—</option>{units.data?.results.map((u) => <option key={u.id} value={u.id}>{u.property_name} · {u.label}</option>)}</SelectField>
        <div className="two"><TextField label={t("mg.tenantName")} required value={f.tenant_name} onChange={on("tenant_name")} error={err?.fields.tenant_name} /><TextField label={t("auth.phone")} required type="tel" value={f.tenant_phone} onChange={on("tenant_phone")} error={err?.fields.tenant_phone} /></div>
        <div className="two"><TextField label={t("mg.start")} type="date" required value={f.start_date} onChange={on("start_date")} error={err?.fields.start_date} /><TextField label={t("mg.end")} type="date" required value={f.end_date} onChange={on("end_date")} error={err?.fields.end_date} /></div>
        <TextField label={t("mg.rent")} type="number" required inputMode="numeric" value={f.rent_amount} onChange={on("rent_amount")} error={err?.fields.rent_amount} />
        <FormError message={err && !Object.keys(err.fields).length ? err.message : undefined} />
        <button className="btn" type="submit" disabled={add.isPending}>{t("common.save")}</button></form>}
      <Async q={leases} skeleton={<ListSkeleton card={false} n={4} />} isEmpty={(d) => d.results.length === 0}>{(d) => (
        <ul className="stack" style={{ listStyle: "none", padding: 0, marginTop: 20 }}>{d.results.map((l) => (
          <li key={l.id} className="card row between wrapx"><div><p><strong>{l.tenant_name}</strong></p><p className="muted">{l.property_name} · {l.unit_label}</p><p className="muted">{dateShort(l.start_date, lang)} – {dateShort(l.end_date, lang)} · {kes(l.rent_amount)}</p></div><StatusTag status={l.status} /></li>))}</ul>)}</Async></div>
  );
}

export function Repairs() {
  const { t } = useI18n();
  const qc = useQueryClient();
  const reps = useQuery({ queryKey: ["repairs"], queryFn: () => api<Page<Repair>>("/repairs/") });
  const vendors = useQuery({ queryKey: ["vendors"], queryFn: () => api<Page<Vendor>>("/vendors/") });
  const patch = useMutation({ mutationFn: ({ id, body }: { id: number; body: object }) => api(`/repairs/${id}/`, { method: "PATCH", body }), onSuccess: () => qc.invalidateQueries({ queryKey: ["repairs"] }) });
  return (
    <div className="wrap page"><h1 className="page-title">{t("mg.repairsTitle")}</h1>
      <Async q={reps} skeleton={<ListSkeleton card={false} n={4} />} isEmpty={(d) => d.results.length === 0}>{(d) => (
        <ul className="stack" style={{ listStyle: "none", padding: 0, marginTop: 20 }}>{d.results.map((r) => (
          <li key={r.id} className="card stack" style={{ ["--gap" as string]: "10px" }}>
            <div className="row between wrapx"><div><p><strong>{r.title}</strong></p><p className="muted">{r.property_name} · {r.unit_label}</p></div><StatusTag status={r.status} /></div>
            {r.description && <p>{r.description}</p>}
            <div className="two">
              <SelectField label={t("mg.assign")} value={r.vendor ?? ""} onChange={(e) => patch.mutate({ id: r.id, body: { vendor: Number(e.target.value) || null } })}><option value="">—</option>{vendors.data?.results.map((v) => <option key={v.id} value={v.id}>{v.name} ({v.trade})</option>)}</SelectField>
              <SelectField label="Status" value={r.status} onChange={(e) => patch.mutate({ id: r.id, body: { status: e.target.value } })}>{(["open", "scheduled", "in_progress", "done", "closed"] as const).map((s) => <option key={s} value={s}>{t(`status.${s}`)}</option>)}</SelectField>
            </div>
            {r.updates.length > 0 && <ol className="timeline" aria-label="Updates">{r.updates.slice(0, 4).map((u) => <li key={u.id}>{u.text}</li>)}</ol>}
          </li>))}</ul>)}</Async></div>
  );
}
export { Icon, Loading, Skeleton };
