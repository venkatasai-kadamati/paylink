"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import * as SelectPrimitive from "@radix-ui/react-select";
import { Check, ChevronDown, ChevronUp } from "lucide-react";
import "./select.css";

type Option = {
  value: string;
  label: string;
  detail?: string;
  suffix?: string;
};

type Props = {
  label: string;
  options: Option[];
  placeholder?: string;
  id?: string;
  name?: string;
  value?: string;
  defaultValue?: string;
  onValueChange?: (value: string) => void;
  required?: boolean;
  disabled?: boolean;
};

// Radix reserves the empty string for a placeholder. Empty filter choices are
// real options; named form fields use ordinary, non-empty banking IDs instead.
const EMPTY_OPTION = "__paylink_all__";

export function Select({
  label, options, placeholder, id, name, value, defaultValue,
  onValueChange, required, disabled,
}: Props) {
  const generatedId = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const [container, setContainer] = useState<HTMLElement | null>(null);
  const [open, setOpen] = useState(false);
  const [placement, setPlacement] = useState<{ side: "top" | "bottom"; offset: number }>({
    side: "bottom", offset: 6,
  });
  const [invalid, setInvalid] = useState(false);
  const [localValue, setLocalValue] = useState(
    defaultValue ?? (placeholder ? "" : options[0]?.value ?? ""),
  );
  const firstValue = options[0]?.value ?? "";
  const current = value ?? (options.some((option) => option.value === localValue)
    ? localValue : placeholder ? "" : firstValue);
  const selected = options.find((option) => option.value === current);
  const wireValue = selected?.value === "" ? EMPTY_OPTION : current;
  const attachTrigger = useCallback((node: HTMLButtonElement | null) => {
    trigger.current = node;
    // A native modal is in the top layer. Its popup must stay inside it,
    // rather than being portaled to the (inert) document body behind it.
    setContainer(node?.closest("dialog") ?? node?.ownerDocument.body ?? null);
  }, []);
  useEffect(() => {
    const form = trigger.current?.form;
    const reset = () => {
      if (value === undefined) setLocalValue(defaultValue ?? (placeholder ? "" : firstValue));
      setInvalid(false);
      setOpen(false);
    };
    form?.addEventListener("reset", reset);
    return () => form?.removeEventListener("reset", reset);
  }, [value, defaultValue, placeholder, firstValue]);

  return (
    <span className="select-field" onInvalidCapture={(event) => {
      event.preventDefault();
      setInvalid(true);
      trigger.current?.focus();
    }}>
      <SelectPrimitive.Root
        value={wireValue}
        onValueChange={(next) => {
          const nextValue = next === EMPTY_OPTION ? "" : next;
          setLocalValue(nextValue);
          setInvalid(false);
          onValueChange?.(nextValue);
        }}
        disabled={disabled || !options.length}
        open={open}
        onOpenChange={(nextOpen) => {
          if (nextOpen && trigger.current) {
            const node = trigger.current;
            const rect = node.getBoundingClientRect();
            const labelTop = node.closest("label")?.getBoundingClientRect().top ?? rect.top;
            const below = node.ownerDocument.documentElement.clientHeight - rect.bottom - 12;
            const above = labelTop - 12;
            // At high zoom, place a flipped menu above the persistent label,
            // not just above its trigger. Radix still sizes the scroll viewport.
            setPlacement(below < 240 && above > below
              ? { side: "top", offset: rect.top - labelTop + 6 }
              : { side: "bottom", offset: 6 });
          }
          setOpen(nextOpen);
        }}
      >
        <SelectPrimitive.Trigger
          ref={attachTrigger}
          id={id ?? generatedId}
          className="select-trigger"
          aria-label={label}
          aria-invalid={invalid || undefined}
          aria-required={required || undefined}
          aria-describedby={invalid ? `${generatedId}-error` : undefined}
        >
          <SelectPrimitive.Value placeholder={placeholder ?? "No options available"}>
            {selected && <span className="select-value">
              <span>{selected.label}</span>
              {selected.suffix && <small>{selected.suffix}</small>}
            </span>}
          </SelectPrimitive.Value>
          <SelectPrimitive.Icon className="select-chevron">
            <ChevronDown size={18} aria-hidden="true" />
          </SelectPrimitive.Icon>
        </SelectPrimitive.Trigger>
        {container && <SelectPrimitive.Portal container={container}>
          <SelectPrimitive.Content
            className="select-menu"
            position="popper"
            side={placement.side}
            sideOffset={placement.offset}
            avoidCollisions={false}
            collisionPadding={12}
            onEscapeKeyDown={(event) => {
              // Escape dismisses the menu, not its containing banking dialog.
              event.preventDefault();
              setOpen(false);
            }}
          >
            <SelectPrimitive.ScrollUpButton className="select-scroll">
              <ChevronUp size={16} aria-hidden="true" />
            </SelectPrimitive.ScrollUpButton>
            <SelectPrimitive.Viewport className="select-options">
              {options.map((option) => <SelectPrimitive.Item
                className="select-option"
                key={option.value}
                value={option.value || EMPTY_OPTION}
                data-value={option.value}
                textValue={option.label}
              >
                <SelectPrimitive.ItemText>
                  <span className="select-option-copy">
                    <span>{option.label}</span>
                    {(option.detail || option.suffix) && <small>
                      {[option.detail, option.suffix].filter(Boolean).join(" · ")}
                    </small>}
                  </span>
                </SelectPrimitive.ItemText>
                <SelectPrimitive.ItemIndicator className="select-check">
                  <Check size={17} aria-hidden="true" />
                </SelectPrimitive.ItemIndicator>
              </SelectPrimitive.Item>)}
            </SelectPrimitive.Viewport>
            <SelectPrimitive.ScrollDownButton className="select-scroll">
              <ChevronDown size={16} aria-hidden="true" />
            </SelectPrimitive.ScrollDownButton>
          </SelectPrimitive.Content>
        </SelectPrimitive.Portal>}
      </SelectPrimitive.Root>
      {(name || required) && <select
        className="select-native"
        aria-hidden="true"
        tabIndex={-1}
        name={name}
        required={required}
        disabled={disabled || !options.length}
        value={current}
        onChange={(event) => {
          setLocalValue(event.target.value);
          setInvalid(false);
          onValueChange?.(event.target.value);
        }}
      >
        {placeholder && <option value="">{placeholder}</option>}
        {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
      </select>}
      {invalid && <small id={`${generatedId}-error`} className="select-error" role="alert">Choose {label.toLowerCase()}.</small>}
    </span>
  );
}
