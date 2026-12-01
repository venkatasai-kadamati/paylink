// Mirrors the API's request validation so people see the same rules before submitting.
export type FieldErrors = Record<string, string>;

export const USERNAME_RE = /^[a-z][a-z0-9_]{2,29}$/;
const EMAIL_RE =
  /^(?=.{6,254}$)(?=.{1,64}@)[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;
const NAME_RE = /^\p{L}[\p{L}\p{M}]*(?:(?:[ '’-]|\. ?)\p{L}[\p{L}\p{M}]*)*\.?$/u;
const HIDDEN_RE = /[\p{Cc}\p{Cs}]/u;

export const MESSAGES = {
  username: "Use 3–30 lowercase letters, numbers, or underscores, starting with a letter.",
  email: "Enter a valid email address, like name@example.com.",
  fullName: "Enter your full name (2–80 characters).",
  nameChars: "Use letters, spaces, hyphens, apostrophes, or periods in your name.",
  password: "Use 10–128 characters with at least one letter and one number.",
  hidden: "Remove line breaks and hidden characters.",
  amount: "Enter an amount between $0.01 and $1,000,000, with at most two decimal places.",
};

export const cleanText = (value: string) => value.replace(/\s+/g, " ").trim();
export const hasHiddenCharacters = (value: string) => HIDDEN_RE.test(value);

export function parseAmountCents(raw: string): number | null {
  const value = raw.trim();
  if (!/^(?:\d+\.?\d{0,2}|\.\d{1,2})$/.test(value)) return null;
  const cents = Math.round(Number(value) * 100);
  return Number.isSafeInteger(cents) && cents >= 1 && cents <= 100000000 ? cents : null;
}

export function usernameProblem(value: string) {
  return USERNAME_RE.test(value) ? "" : MESSAGES.username;
}

export function validateRegistration(d: {
  full_name: string;
  username: string;
  email: string;
  password: string;
}): FieldErrors {
  const errors: FieldErrors = {};
  const length = (value: string) => [...value].length;
  if (hasHiddenCharacters(d.full_name)) errors.full_name = MESSAGES.hidden;
  else if (length(d.full_name) < 2 || length(d.full_name) > 80) errors.full_name = MESSAGES.fullName;
  else if (!NAME_RE.test(d.full_name)) errors.full_name = MESSAGES.nameChars;
  if (!USERNAME_RE.test(d.username)) errors.username = MESSAGES.username;
  if (!EMAIL_RE.test(d.email)) errors.email = MESSAGES.email;
  if (
    length(d.password) < 10 ||
    length(d.password) > 128 ||
    !/\p{L}/u.test(d.password) ||
    !/\p{Nd}/u.test(d.password)
  )
    errors.password = MESSAGES.password;
  return errors;
}
