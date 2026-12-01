"use client";
import { FormEvent, useState } from "react";
import { cleanText, validateRegistration, type FieldErrors } from "./validation";
import {
  ArrowLeftRight,
  ArrowRight,
  Check,
  Eye,
  EyeOff,
  LoaderCircle,
  LockKeyhole,
  Landmark,
  MessageSquare,
  Users,
} from "lucide-react";

export function Auth({
  onLogin,
}: {
  onLogin: (user: { id: string; username: string; full_name: string }) => void;
}) {
  const [register, setRegister] = useState(false),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [show, setShow] = useState(false),
    [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  async function request(path: string, data: unknown) {
    setBusy(true);
    setError("");
    try {
      const r = await fetch("/api/auth/" + path, {
        signal: AbortSignal.timeout(60000),
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data),
      });
      if (!r.ok) {
        const b = await r.json();
        if (b.errors && typeof b.errors === "object") {
          setFieldErrors(b.errors);
          if (Object.keys(b.errors).length > 1) throw new Error("Please fix the highlighted fields.");
        }
        throw new Error(
          typeof b.detail === "string"
            ? b.detail
            : "Please check your details and try again.",
        );
      }
      onLogin(await r.json());
    } catch (e) {
      setError(
        (e as Error).name === "TimeoutError"
          ? "The server is taking longer to respond. Please try again."
          : (e as Error).message,
      );
    } finally {
      setBusy(false);
    }
  }
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const raw = Object.fromEntries(new FormData(form)) as Record<string, string>;
    setError("");
    if (!register) {
      const login = { username: raw.username.trim(), password: raw.password };
      const missing: FieldErrors = {};
      if (!login.username) missing.username = "Enter your username or email.";
      if (!login.password) missing.password = "Enter your password.";
      setFieldErrors(missing);
      if (Object.keys(missing).length) return focusFirst(form, missing);
      return request("login", login);
    }
    const data = {
      full_name: cleanText(raw.full_name),
      username: raw.username.trim().toLowerCase(),
      email: raw.email.trim().toLowerCase(),
      password: raw.password,
    };
    const problems = validateRegistration(data);
    setFieldErrors(problems);
    if (Object.keys(problems).length) return focusFirst(form, problems);
    request("register", data);
  }
  function focusFirst(form: HTMLFormElement, errors: FieldErrors) {
    setError(Object.values(errors).length > 1 ? "Please fix the highlighted fields." : Object.values(errors)[0]);
    const first = ["full_name", "username", "email", "password"].find((f) => errors[f]);
    form.querySelector<HTMLInputElement>('[name="' + first + '"]')?.focus();
  }
  function clearFieldError(e: FormEvent<HTMLFormElement>) {
    const name = (e.target as HTMLInputElement).name;
    if (fieldErrors[name]) setFieldErrors(({ [name]: _, ...rest }) => rest);
  }
  const invalid = (name: string, hint?: string) => ({
    "aria-invalid": !!fieldErrors[name],
    "aria-describedby":
      [hint, fieldErrors[name] ? name + "-error" : ""].filter(Boolean).join(" ") || undefined,
  });
  const fieldError = (name: string) =>
    fieldErrors[name] ? (
      <span className="field-error" id={name + "-error"}>
        {fieldErrors[name]}
      </span>
    ) : null;
  return (
    <main className="auth-layout">
      <section className="auth-story" aria-label="About PayLink">
        <a className="logo" href="/">
          <span className="logo-mark">
            <ArrowLeftRight size={22} />
          </span>
          PayLink
        </a>
        <div className="story-copy">
          <h2>
            All your accounts.
            <br />
            <em>One clear view.</em>
          </h2>
          <p>
            Check balances, send simulated payments and manage shared accounts
            in one place.
          </p>
        </div>
        <div className="auth-illustration">
          <div>
            <span className="auth-feature-icon">
              <Landmark size={21} aria-hidden="true" />
            </span>
            <span>
              <strong>One view of your accounts</strong>
              <small>Personal balances. Shared possibilities.</small>
            </span>
          </div>
          <div>
            <span className="auth-feature-icon">
              <Users size={21} aria-hidden="true" />
            </span>
            <span>
              <strong>Better, together</strong>
              <small>Joint accounts, by invitation.</small>
            </span>
          </div>
          <div>
            <span className="auth-feature-icon">
              <MessageSquare size={21} aria-hidden="true" />
            </span>
            <span>
              <strong>A little help from PayBot</strong>
              <small>Answers from your own account activity.</small>
            </span>
          </div>
        </div>
        <footer>
          <LockKeyhole size={15} aria-hidden="true" />
          <span>A banking simulation. No real money moves.</span>
        </footer>
      </section>
      <section className="auth-entry">
        <div className="auth-top">
          <span className="auth-mobile-brand">PayLink</span>
          <span>
            <span className="auth-toggle-copy">
              {register ? "Already have an account?" : "New to PayLink?"}
            </span>{" "}
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                setRegister(!register);
                setError("");
                setShow(false);
              }}
            >
              {register ? "Sign in" : "Create account"} <ArrowRight size={14} />
            </button>
          </span>
        </div>
        <div className="auth-content">
          <div className="auth-title">
            <h1>{register ? "Create your account" : "Welcome back"}</h1>
            <p>
              {register
                ? "Start with a profile and $200 in simulated funds. No real bank details needed."
                : "Sign in to your PayLink workspace."}
            </p>
          </div>
          <form
            onSubmit={submit}
            onInput={clearFieldError}
            noValidate
            key={register ? "register" : "login"}
            aria-busy={busy}
          >
            {register && (
              <label>
                Full name
                <input
                  name="full_name"
                  required
                  maxLength={80}
                  autoComplete="name"
                  placeholder="Your full name"
                  {...invalid("full_name")}
                />
                {fieldError("full_name")}
              </label>
            )}
            <div>
              <label>
                {register ? "Username" : "Username or email"}
                <input
                  name="username"
                  required
                  autoComplete="username"
                  {...invalid("username", register ? "username-hint" : undefined)}
                  minLength={register ? 3 : undefined}
                  maxLength={register ? 30 : undefined}
                  pattern={register ? "[a-z][a-z0-9_]{2,29}" : undefined}
                  placeholder={
                    register
                      ? "e.g. jordan_lee"
                      : "Enter your username or email"
                  }
                />
              </label>
              {register && (
                <span id="username-hint" className="field-hint">
                  3–30 lowercase letters, numbers, or underscores. Start with a
                  letter.
                </span>
              )}
              {fieldError("username")}
            </div>
            {register && (
              <label>
                Email address
                <input
                  name="email"
                  type="email"
                  required
                  autoComplete="email"
                  placeholder="you@example.com"
                  {...invalid("email")}
                />
                {fieldError("email")}
              </label>
            )}
            <label>
              Password
              <div className="password-field">
                <input
                  name="password"
                  type={show ? "text" : "password"}
                  minLength={register ? 10 : 1}
                  maxLength={128}
                  required
                  autoComplete={register ? "new-password" : "current-password"}
                  {...invalid("password")}
                  placeholder={
                    register ? "At least 10 characters, with a letter and a number" : "Enter your password"
                  }
                />
                <button
                  type="button"
                  aria-label={show ? "Hide password" : "Show password"}
                  onClick={() => setShow(!show)}
                >
                  {show ? <EyeOff size={18} /> : <Eye size={18} />}
                </button>
              </div>
              {fieldError("password")}
            </label>
            {register && (
              <div className="registration-note">
                <span>
                  <Check size={15} /> $200 simulated opening balance
                </span>
                <span>
                  <Check size={15} /> No real bank details needed
                </span>
              </div>
            )}
            {error && (
              <div className="error" role="alert">
                {error}
              </div>
            )}
            <button className="button primary full auth-submit" disabled={busy}>
              {busy ? (
                <>
                  <LoaderCircle className="spin" size={18} aria-hidden="true" />
                  <span>{register ? "Creating account…" : "Signing in…"}</span>
                </>
              ) : (
                <>
                  {register ? "Create account" : "Sign in"}
                  <ArrowRight size={18} />
                </>
              )}
            </button>
          </form>
          {process.env.NEXT_PUBLIC_DEMO_ENABLED === "true" && !register && (
            <section className="auth-demos" aria-labelledby="demo-profiles">
              <div className="demo-divider">
                <span>Explore with a demo</span>
              </div>
              <div className="section-heading">
                <h3 id="demo-profiles">Demo profiles</h3>
                <span>No password needed</span>
              </div>
              <div className="demo-profile-grid">
                {[
                  { name: "Sai", username: "sai", initials: "SK" },
                  {
                    name: "Siddhardth",
                    username: "siddhardth",
                    initials: "SP",
                  },
                ].map((d) => (
                  <button
                    key={d.username}
                    disabled={busy}
                    aria-label={"Sign in as " + d.name}
                    onClick={() => request("demo", { username: d.username })}
                  >
                    <span className="avatar">{d.initials}</span>
                    <span>
                      <strong>{d.name}</strong>
                      <small>@{d.username}</small>
                    </span>
                    <ArrowRight size={16} />
                  </button>
                ))}
              </div>
            </section>
          )}
          <p className="auth-safety">
            <LockKeyhole size={15} aria-hidden="true" /> Banking simulation · No
            real money moves
          </p>
        </div>
        <footer className="auth-footer">
          <span>PayLink · Banking simulation</span>
          <span>No real money moves.</span>
        </footer>
      </section>
    </main>
  );
}
