"use client";
import { Select } from "./select";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { cleanText, hasHiddenCharacters, MESSAGES, parseAmountCents, usernameProblem } from "./validation";
import {
  ArrowDownLeft,
  ArrowRight,
  Check,
  Copy,
  Inbox,
  Landmark,
  LoaderCircle,
  LogOut,
  RotateCcw,
  Users,
} from "lucide-react";

export type Invitation = {
  id: string;
  account_id: string;
  account_label: string;
  bank_name: string;
  inviter_id: string;
  invitee_id: string;
  inviter_name: string;
  inviter_username: string;
  invitee_name: string;
  invitee_username: string;
  status: string;
  expires_at: string;
  created_at: string;
};
type Account = {
  id: string;
  label: string;
  bank_name: string;
  account_type: string;
  last4: string;
  holder_count: number;
  balance_cents: number;
  active: boolean;
};
type Transfer = {
  id: string;
  amount_cents: number;
  memo: string;
  created_at: string;
  direction: string;
  source_label: string;
  destination_label: string;
  counterparty: string;
};
type Ledger = {
  transfer_id: string;
  category_code?: string | null;
  postings: { side: string; account_id: string; delta_cents: number }[];
  reversal: {
    original_transfer_id: string;
    reversing_transfer_id: string;
    reason: string;
  } | null;
};
const money = (n: number) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(
    n / 100,
  );
async function api<T>(path: string, body?: unknown): Promise<T> {
  const r = await fetch(
    "/api" + path,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : undefined,
  );
  if (!r.ok) {
    const b = await r
      .json()
      .catch(() => ({ detail: "Could not connect. Try again." }));
    throw new Error(
      typeof b.detail === "string" ? b.detail : "Please check your details.",
    );
  }
  return r.json();
}

export function InvitationCenter({
  items,
  userId,
  onRefresh,
}: {
  items: Invitation[];
  userId: string;
  onRefresh: () => void;
}) {
  const [history, setHistory] = useState(false),
    [busy, setBusy] = useState(""),
    [error, setError] = useState("");
  const visible = items.filter((i) =>
    history ? i.status !== "pending" : i.status === "pending",
  );
  async function decide(id: string, decision: string) {
    setBusy(id);
    setError("");
    try {
      await api("/account-invitations/" + id + "/decision", { decision });
      onRefresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  }
  return (
    <section className="invitations-panel">
      <div className="section-heading">
        <div>
          <h2>Joint account requests</h2>
          <p className="muted">
            An account becomes joint only after an invitation is accepted.
          </p>
        </div>
        <div className="filters">
          <button
            className={!history ? "selected" : ""}
            aria-pressed={!history}
            onClick={() => setHistory(false)}
          >
            Pending{" "}
            <span>{items.filter((i) => i.status === "pending").length}</span>
          </button>
          <button
            className={history ? "selected" : ""}
            aria-pressed={history}
            onClick={() => setHistory(true)}
          >
            History
          </button>
        </div>
      </div>
      {error && (
        <div role="alert" className="error">
          {error}
        </div>
      )}
      <div className="invitation-list">
        {visible.map((i) => {
          const incoming = i.invitee_id === userId;
          return (
            <article className="invitation-card" key={i.id}>
              <span className="invitation-icon">
                <Users size={23} />
              </span>
              <div className="invitation-copy">
                <div className="invitation-title">
                  <h3>{i.account_label}</h3>
                  <span className={"invitation-status " + i.status}>
                    {i.status}
                  </span>
                </div>
                <p>
                  {incoming
                    ? `${i.inviter_name} (@${i.inviter_username}) invited you`
                    : `Invitation to ${i.invitee_name} (@${i.invitee_username})`}
                </p>
                <small>
                  {i.bank_name} · {i.status === "pending" ? "Expires" : "Sent"}{" "}
                  {new Date(
                    i.status === "pending" ? i.expires_at : i.created_at,
                  ).toLocaleDateString()}
                </small>
              </div>
              {i.status === "pending" && (
                <div className="invitation-actions">
                  {incoming ? (
                    <>
                      <button
                        className="button secondary small"
                        disabled={!!busy}
                        onClick={() => decide(i.id, "declined")}
                      >
                        Decline
                      </button>
                      <button
                        className="button primary small"
                        disabled={!!busy}
                        onClick={() => decide(i.id, "accepted")}
                      >
                        {busy === i.id ? (
                          <LoaderCircle className="spin" size={16} />
                        ) : (
                          <Check size={16} />
                        )}
                        Accept invitation
                      </button>
                    </>
                  ) : (
                    <button
                      className="text-button"
                      disabled={!!busy}
                      onClick={() => decide(i.id, "cancelled")}
                    >
                      Cancel invitation
                    </button>
                  )}
                </div>
              )}
            </article>
          );
        })}
        {!visible.length && (
          <div className="empty invitation-empty">
            <Inbox size={32} />
            <h3>{history ? "No past invitations" : "You’re all caught up."}</h3>
            <p>
              {history
                ? "Accepted, declined and cancelled invitations appear here."
                : "New account invitations will appear here. Invite someone from Accounts to get started."}
            </p>
          </div>
        )}
      </div>
    </section>
  );
}

type Category = { code: string; label: string; total_cents: number };
const RETURN_WINDOW_MS = 5 * 60 * 1000;

export function TransferReceipt({
  transfer,
  accounts,
  hidden,
  onPendingChange,
  onCategorySaved,
  onReturned,
}: {
  transfer: Transfer;
  accounts: Account[];
  hidden: boolean;
  onPendingChange: (pending: boolean) => void;
  onCategorySaved: () => void;
  onReturned: () => void;
}) {
  const [ledger, setLedger] = useState<Ledger | null>(null);
  const [categories, setCategories] = useState<Category[]>([]);
  const [category, setCategory] = useState("");
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);
  const [saved, setSaved] = useState(false);
  const [returning, setReturning] = useState(false);
  const [reason, setReason] = useState("");
  const returnKey = useRef("");
  const copyButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    let cancelled = false;
    setError("");
    Promise.all([
      api<Ledger>("/transfers/" + transfer.id + "/detail"),
      transfer.direction === "sent" ? api<Category[]>("/spending-categories") : Promise.resolve([]),
    ]).then(([receipt, options]) => {
      if (!cancelled) {
        setLedger(receipt);
        setCategory(receipt.category_code ?? "");
        setCategories(options);
      }
    }).catch((e) => {
      if (!cancelled) setError(e.message);
    });
    return () => { cancelled = true; };
  }, [transfer.id, transfer.direction, version]);

  const received = ledger?.postings?.find((p) => p.side === "credit");
  const canReturn =
    !!received &&
    accounts.some((a) => a.id === received.account_id && a.active) &&
    !ledger?.reversal &&
    Date.now() - new Date(transfer.created_at).getTime() < RETURN_WINDOW_MS;

  async function returnPayment(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    onPendingChange(true);
    setError("");
    if (!returnKey.current) returnKey.current = crypto.randomUUID();
    try {
      await api("/transfers/" + transfer.id + "/return", {
        reason,
        idempotency_key: returnKey.current,
      });
      setReturning(false);
      setVersion((v) => v + 1);
      onReturned();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      onPendingChange(false);
    }
  }

  async function saveCategory(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    onPendingChange(true);
    setError("");
    try {
      await api("/transfers/" + transfer.id + "/category", { category_code: category || null });
      setLedger((previous) => previous ? { ...previous, category_code: category || null } : previous);
      setSaved(true);
      onCategorySaved();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      onPendingChange(false);
    }
  }
  return (
    <>
      <div className="receipt-hero">
        <span className="receipt-seal">
          <Check size={26} />
        </span>
        <span className="muted" role="status">
          {ledger?.reversal ? "Returned transfer" : "Completed transfer"}
        </span>
        <div className="receipt-amount">
          {hidden ? "••••••" : money(transfer.amount_cents)}
        </div>
        <p>
          {transfer.direction === "received"
            ? `From ${transfer.counterparty}`
            : transfer.direction === "internal"
              ? "Between your accounts"
              : `To ${transfer.counterparty}`}
        </p>
      </div>
      <dl className="receipt-list">
        <div>
          <dt>From</dt>
          <dd>{transfer.source_label}</dd>
        </div>
        <div>
          <dt>To</dt>
          <dd>{transfer.destination_label}</dd>
        </div>
        <div>
          <dt>Date</dt>
          <dd>{new Date(transfer.created_at).toLocaleString()}</dd>
        </div>
        <div>
          <dt>Note</dt>
          <dd>{transfer.memo || "No note added"}</dd>
        </div>
        <div>
          <dt>Reference</dt>
          <dd className="mono">{transfer.id}</dd>
        </div>
      </dl>
      {ledger && (
        <details className="ledger-detail">
          <summary>
            Account entries <span>Balanced record</span>
          </summary>
          <p>Equal and opposite entries keep this transfer balanced.</p>
          <dl>
            {(ledger.postings ?? []).map((p) => (
              <div key={p.side}>
                <dt>
                  {p.side === "debit"
                    ? transfer.source_label
                    : transfer.destination_label}
                  <small>{p.side === "debit" ? "Debited" : "Credited"}</small>
                </dt>
                <dd>
                  {hidden
                    ? "••••••"
                    : `${p.delta_cents > 0 ? "+" : "−"}${money(Math.abs(p.delta_cents))}`}
                </dd>
              </div>
            ))}
          </dl>
        </details>
      )}
      {ledger?.reversal && (
        <div className="info-note">
          <RotateCcw size={18} />
          <span>
            {ledger.reversal.original_transfer_id === transfer.id
              ? "This payment was returned."
              : "This is the return payment."}
            <br />
            Reason: {ledger.reversal.reason}
            <small className="mono">
              Linked reference:{" "}
              {ledger.reversal.original_transfer_id === transfer.id
                ? ledger.reversal.reversing_transfer_id
                : ledger.reversal.original_transfer_id}
            </small>
          </span>
        </div>
      )}
      {error && (
        <div className="error" role="alert">
          {error}
          {!ledger && (
            <button onClick={() => setVersion((v) => v + 1)}> Retry</button>
          )}
        </div>
      )}
      <button
        ref={copyButton}
        className="button secondary full"
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(transfer.id);
            setCopied(true);
          } catch {
            setError("Select the reference above to copy it.");
          }
        }}
      >
        <Copy size={16} />
        {copied ? "Reference copied" : "Copy transfer ID"}
      </button>
      <span className="sr-only" role="status">
        {copied ? "Transfer reference copied to clipboard." : ""}
      </span>
      {canReturn && !returning && (
        <button className="button ghost full" onClick={() => setReturning(true)}>
          <RotateCcw size={16} />
          Return this payment
        </button>
      )}
      {returning && (
        <form className="return-form" onSubmit={returnPayment}>
          <h3>Return {hidden ? "this amount" : money(transfer.amount_cents)}?</h3>
          <p>
            This sends the full amount back to the original account. The
            original transfer stays in your history. Returns are available
            for 5 minutes after a payment.
          </p>
          <label>
            Reason
            <input
              autoFocus
              value={reason}
              disabled={busy}
              onChange={(e) => {
                setReason(e.target.value);
                returnKey.current = "";
              }}
              required
              maxLength={140}
              placeholder="e.g. Duplicate payment"
            />
          </label>
          <div className="section-actions">
            <button
              type="button"
              className="button secondary"
              disabled={busy}
              onClick={() => {
                setReturning(false);
                copyButton.current?.focus();
              }}
            >
              Keep payment
            </button>
            <button className="button primary" disabled={busy || !reason.trim()}>
              {busy ? <LoaderCircle className="spin" size={16} /> : <ArrowDownLeft size={16} />}
              {busy ? "Returning payment…" : "Confirm return"}
            </button>
          </div>
        </form>
      )}
      {categories.length > 0 && (
        <form className="payment-action" onSubmit={saveCategory}>
          <label>
            Spending category
            <Select label="Spending category" value={category} disabled={busy}
              onValueChange={(next) => { setCategory(next); setSaved(false); }}
              options={[{ value: "", label: "Uncategorized" }, ...categories.map((option) => ({ value: option.code, label: option.label }))]} />
          </label>
          <button className="button secondary" disabled={busy || category === (ledger?.category_code ?? "")}>Save category</button>
          {saved && <span className="muted" role="status">Category saved</span>}
        </form>
      )}
    </>
  );
}

export function AccountDetails({
  account,
  hidden,
  onActivity,
  onShare,
  onLeft,
  onPendingChange,
}: {
  account: Account;
  hidden: boolean;
  onActivity: () => void;
  onShare: () => void;
  onLeft: () => void;
  onPendingChange?: (pending: boolean) => void;
}) {
  const [owners, setOwners] = useState<
      { full_name: string; username: string; joined_at: string }[]
    >([]),
    [error, setError] = useState(""),
    [confirming, setConfirming] = useState(false),
    [leaving, setLeaving] = useState(false);
  useEffect(() => {
    onPendingChange?.(leaving);
    return () => onPendingChange?.(false);
  }, [leaving, onPendingChange]);
  useEffect(() => {
    let cancelled = false;
    api<typeof owners>("/accounts/" + account.id + "/holders")
      .then((v) => {
        if (!cancelled) setOwners(v);
      })
      .catch((e) => {
        if (!cancelled) setError(e.message);
      });
    return () => {
      cancelled = true;
    };
  }, [account.id]);
  async function leaveAccount() {
    setLeaving(true);
    setError("");
    try {
      await api("/accounts/" + account.id + "/leave", {});
      onLeft();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLeaving(false);
    }
  }
  return (
    <>
      <div className="account-detail-hero">
        <Landmark size={29} />
        <span>
          {account.bank_name} · {account.account_type}
        </span>
        <strong>{hidden ? "••••••" : money(account.balance_cents)}</strong>
        <small>Available balance · ••{account.last4}</small>
      </div>
      <div className="section-heading">
        <h3>Account owners</h3>
        <span className="pill">
          {account.holder_count > 1 ? "Joint account" : "Personal account"}
        </span>
      </div>
      <p className="muted owners-note">
        Every owner can view activity and use the shared balance.
      </p>
      {owners.map((o) => (
        <div className="owner-row" key={o.username}>
          <span className="avatar">
            {o.full_name
              .split(" ")
              .map((w) => w[0])
              .slice(0, 2)
              .join("")}
          </span>
          <div>
            <strong>{o.full_name}</strong>
            <small>@{o.username}</small>
          </div>
          <span className="pill">Owner</span>
        </div>
      ))}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      <button
        className="button primary full"
        disabled={leaving}
        onClick={onActivity}
      >
        View account activity
        <ArrowRight size={17} />
      </button>
      {account.active && (
        <button
          className="button ghost full"
          disabled={leaving}
          onClick={onShare}
        >
          <Users size={17} />
          Invite a joint owner
        </button>
      )}
      {account.holder_count > 1 && !confirming && (
        <button
          className="button ghost full"
          disabled={leaving}
          onClick={() => {
            setError("");
            setConfirming(true);
          }}
        >
          <LogOut size={17} />
          Leave account
        </button>
      )}
      {account.holder_count > 1 && confirming && (
        <div className="return-form">
          <h3>Leave {account.label}?</h3>
          <p>
            You will lose access to this shared account and its balance. The
            remaining{" "}
            {account.holder_count === 2 ? "owner keeps" : "owners keep"} the
            account and its funds.
          </p>
          <div className="section-actions">
            <button
              type="button"
              className="button secondary"
              disabled={leaving}
              onClick={() => setConfirming(false)}
            >
              Stay on account
            </button>
            <button
              type="button"
              className="button primary"
              disabled={leaving}
              onClick={leaveAccount}
            >
              {leaving ? (
                <LoaderCircle className="spin" size={16} />
              ) : (
                <LogOut size={16} />
              )}
              {leaving ? "Leaving account…" : "Confirm leave"}
            </button>
          </div>
        </div>
      )}
    </>
  );
}


type PaymentRequest = {
  id: string;
  payer_id: string;
  requester_name: string;
  payer_name: string;
  destination_account_id: string;
  destination_label: string;
  amount_cents: number;
  memo: string;
  status: "pending" | "paid" | "declined" | "cancelled";
};

export function PaymentRequests({ accounts, userId, hidden, onRefresh }: {
  accounts: Account[];
  userId: string;
  hidden: boolean;
  onRefresh: () => Promise<unknown>;
}) {
  const [items, setItems] = useState<PaymentRequest[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const requestKey = useRef<{ id: string; payload: string } | null>(null);
  const activeAccounts = accounts.filter((a) => a.active);
  const load = useCallback(async () => {
    try { setItems(await api<PaymentRequest[]>("/payment-requests")); }
    catch (e) { setError((e as Error).message); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const data = new FormData(form);
    const username = String(data.get("username") || "").trim().toLowerCase();
    const cents = parseAmountCents(String(data.get("amount") || ""));
    const memo = String(data.get("memo") || "");
    const problem = usernameProblem(username) || (cents === null ? MESSAGES.amount : "") ||
      (hasHiddenCharacters(memo) ? MESSAGES.hidden : "");
    if (problem || cents === null) {
      setError(problem);
      return;
    }
    const body = {
      username,
      amount_cents: cents,
      destination_account_id: data.get("destination"),
      memo: cleanText(memo),
    };
    const payload = JSON.stringify(body);
    if (requestKey.current?.payload !== payload) requestKey.current = { id: crypto.randomUUID(), payload };
    setBusy(true);
    setError("");
    try {
      await api("/payment-requests", { ...body, id: requestKey.current.id });
      requestKey.current = null;
      form.reset();
      await load();
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  async function decide(id: string, decision: "paid" | "declined" | "cancelled", source?: FormDataEntryValue | null) {
    setBusy(true);
    setError("");
    try {
      await api("/payment-requests/" + id + "/decision", { decision, source_account_id: source ?? null });
      await load();
      if (decision === "paid") await onRefresh();
    } catch (e) {
      await load();
      setError((e as Error).message);
    }
    finally { setBusy(false); }
  }

  return <section className="activity-panel payment-requests-panel" aria-labelledby="payment-requests">
    <div className="section-heading">
      <h2 id="payment-requests">Payment requests</h2>
      <button className="button secondary small" onClick={() => { setError(""); void load(); }}>Refresh requests</button>
    </div>
    {error && <div className="error" role="alert">{error}</div>}
    <details className="payment-action">
      <summary>Request money</summary>
      <form className="payment-action" onSubmit={submit}>
        <label>Payer username<input name="username" maxLength={30} required /></label>
        <label>Deposit to
          <Select label="Deposit to" name="destination" required options={activeAccounts.map(a => ({
            value: a.id, label: a.label, detail: a.bank_name, suffix: `••${a.last4}`,
          }))} />
        </label>
        <label>Requested amount<input name="amount" inputMode="decimal" required maxLength={10} placeholder="12.34" /></label>
        <label>Request note<input name="memo" maxLength={140} /></label>
        <button className="button primary" disabled={busy || !activeAccounts.length}>Send request</button>
      </form>
    </details>
    {items.length === 0 ? <p className="muted payment-action">No payment requests yet.</p> :
      <ul className="payment-request-list">
        {items.map(item => {
          const incoming = item.payer_id === userId;
          const sources = activeAccounts.filter(a => a.id !== item.destination_account_id);
          return <li key={item.id}>
            <strong>{hidden ? "••••••" : money(item.amount_cents)} {incoming ? "from you · " + item.requester_name : "requested from " + item.payer_name}</strong>
            <p>{item.destination_label} · {item.status}{item.memo ? " · " + item.memo : ""}</p>
            {incoming && item.status === "pending" && <form onSubmit={e => {
              e.preventDefault();
              void decide(item.id, "paid", new FormData(e.currentTarget).get("source"));
            }}>
              <label>Pay from
                <Select label="Pay from" name="source" required placeholder="Choose an account"
                  options={sources.map(a => ({ value: a.id, label: a.label, detail: a.bank_name, suffix: `••${a.last4}` }))} />
              </label>
              <div className="section-actions">
                <button className="button primary small" disabled={busy || !sources.length}>Pay request</button>
                <button type="button" className="button secondary small" disabled={busy} onClick={() => decide(item.id,"declined")}>Decline request</button>
              </div>
            </form>}
            {!incoming && item.status === "pending" &&
              <button className="button secondary small" disabled={busy} onClick={() => decide(item.id, "cancelled")}>
                Cancel request
              </button>}
          </li>;
        })}
      </ul>}
  </section>;
}

export function CategoryTotals({ hidden, version }: { hidden: boolean; version: number }) {
  const [items, setItems] = useState<Category[]>([]);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    api<Category[]>("/spending-categories").then((rows) => {
      if (active) { setItems(rows); setFailed(false); }
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [version]);
  return <details className="activity-panel payment-action">
    <summary>Spending by category</summary>
    {failed ? <p role="alert">Category totals are unavailable. Reopen Activity to retry.</p> :
      <dl className="receipt-list">
        {items.map(item => <div key={item.code}><dt>{item.label}</dt><dd>{hidden ? "••••••" : money(item.total_cents)}</dd></div>)}
      </dl>}
    <MonthlyBudgets hidden={hidden} version={version} />
  </details>;
}

type BudgetCategory = { code: string; label: string; spent_cents: number; limit_cents: number | null };
type Budgets = { month_start: string; categories: BudgetCategory[] };

function MonthlyBudgets({ hidden, version }: { hidden: boolean; version: number }) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<Budgets>();
  const [selected, setSelected] = useState("food");
  const [amount, setAmount] = useState("");
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const saveButton = useRef<HTMLButtonElement>(null);
  const removeButton = useRef<HTMLButtonElement>(null);
  const category = data?.categories.find(item => item.code === selected);
  useEffect(() => {
    if (!open) return;
    let active = true;
    api<Budgets>("/spending-budgets").then(rows => {
      if (active) { setData(rows); setError(""); }
    }).catch(() => {
      if (active) setError("Budgets are unavailable. Close and reopen this section to retry.");
    });
    return () => { active = false; };
  }, [open, version]);

  async function changeBudget(limit: number | null) {
    if (!data || busy) return;
    setBusy(true);
    setError("");
    setStatus("");
    try {
      const saved = await api<{ limit_cents: number | null }>("/spending-budgets", {
        category_code: selected, month_start: data.month_start, limit_cents: limit,
      });
      if (limit === null && document.activeElement === removeButton.current) {
        saveButton.current?.focus();
      }
      setData(previous => previous?.month_start === data.month_start ? {
        ...previous,
        categories: previous.categories.map(item => item.code === selected ? { ...item, limit_cents: saved.limit_cents } : item),
      } : previous);
      setStatus(limit === null ? "Budget removed." : "Budget saved.");
      setAmount("");
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  return <details className="payment-action monthly-budgets" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>Monthly budgets</summary>
    {error && <p className="error" role="alert">{error}</p>}
    {!data && open && !error && <p role="status">Loading budgets…</p>}
    {data && <>
      <p className="muted">
        {new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric", timeZone: "UTC" })
          .format(new Date(data.month_start + "T00:00:00Z"))}
        {" · Central time. Budgets track categorized spending; they don’t block payments."}
      </p>
      <dl className="receipt-list">
        {data.categories.map(item => {
          const limit = item.limit_cents;
          const remaining = limit === null ? 0 : limit - item.spent_cents;
          return <div key={item.code}><dt>{item.label}</dt>
            <dd>{hidden ? "••••••" :
              <>{money(item.spent_cents)} spent{limit === null ? " · No limit set" :
                <> of {money(limit)} · {remaining === 0 ? "Limit reached" :
                  remaining < 0 ? money(-remaining) + " over" : money(remaining) + " left"}</>}</>}
            </dd>
          </div>;
        })}
      </dl>
      {hidden ? <p className="muted">Show amounts to edit budgets.</p> :
        <form onSubmit={e => {
          e.preventDefault();
          if (busy) return;
          const cents = parseAmountCents(amount);
          if (cents === null) {
            setError("Enter a budget between $0.01 and $1,000,000, with at most two decimal places.");
            return;
          }
          void changeBudget(cents);
        }}>
          <label>Budget category
            <Select label="Budget category" value={selected} disabled={busy} onValueChange={next => {
              setSelected(next); setAmount(""); setError(""); setStatus("");
            }} options={data.categories.map(item => ({ value: item.code, label: item.label }))} />
          </label>
          <label>Budget limit (USD)
            <input value={amount} onChange={e => setAmount(e.target.value)}
              inputMode="decimal" placeholder="50.00" maxLength={10} required readOnly={busy} />
          </label>
          <div className="section-actions">
            <button ref={saveButton} className="button primary small" aria-disabled={busy}>Save budget</button>
            {category?.limit_cents != null &&
              <button ref={removeButton} type="button" className="button secondary small" aria-disabled={busy} onClick={() => changeBudget(null)}>
                Remove budget
              </button>}
          </div>
        </form>}
      {status && <p role="status">{status}</p>}
    </>}
  </details>;
}
