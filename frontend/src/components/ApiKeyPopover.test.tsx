import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { geminiKeyHeaders, GEMINI_KEY_HEADER, GEMINI_KEY_STORAGE_KEY } from "../api/geminiKey";
import { ApiKeyPopover } from "./ApiKeyPopover";

const VALID_KEY = "AIzaSyA-valid-test-key-123456";

describe("ApiKeyPopover", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("uses the configured runtime key when no custom key is saved", () => {
    render(<ApiKeyPopover />);

    fireEvent.click(screen.getByRole("button", { name: "Add a Google AI Studio API key" }));

    expect(screen.getByText(/configured runtime\/environment key/i)).toBeInTheDocument();
    expect(geminiKeyHeaders()).toEqual({});
  });

  it("stores a custom key, sends it as the extraction header, and clears it", () => {
    render(<ApiKeyPopover />);
    fireEvent.click(screen.getByRole("button", { name: "Add a Google AI Studio API key" }));

    const input = screen.getByLabelText("API key");
    expect(input).toHaveAttribute("type", "password");
    fireEvent.change(input, { target: { value: VALID_KEY } });
    fireEvent.click(screen.getByRole("button", { name: "Show API key" }));
    expect(input).toHaveAttribute("type", "text");
    fireEvent.click(screen.getByRole("button", { name: "Done" }));

    expect(window.localStorage.getItem(GEMINI_KEY_STORAGE_KEY)).toBe(VALID_KEY);
    expect(geminiKeyHeaders()).toEqual({ [GEMINI_KEY_HEADER]: VALID_KEY });
    expect(screen.getByText("AI Studio Key Set")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Google AI Studio API key set" }));
    expect(screen.getByText(/saving it does not confirm validity/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear key" }));

    expect(window.localStorage.getItem(GEMINI_KEY_STORAGE_KEY)).toBeNull();
    expect(geminiKeyHeaders()).toEqual({});
    expect(screen.getByText("API Key")).toBeInTheDocument();
  });

  it("shows validation and storage failures instead of silently falling back", () => {
    render(<ApiKeyPopover />);
    fireEvent.click(screen.getByRole("button", { name: "Add a Google AI Studio API key" }));
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "invalid" } });
    fireEvent.click(screen.getByRole("button", { name: "Done" }));

    expect(screen.getByRole("alert")).toHaveTextContent("looks incomplete");
    expect(geminiKeyHeaders()).toEqual({});

    fireEvent.change(screen.getByLabelText("API key"), { target: { value: VALID_KEY } });
    vi.spyOn(window.localStorage, "setItem").mockImplementation(() => {
      throw new DOMException("Storage is unavailable");
    });
    fireEvent.click(screen.getByRole("button", { name: "Done" }));

    expect(screen.getByRole("alert")).toHaveTextContent("Could not save the API key");
    expect(screen.getByRole("dialog", { name: "Google AI Studio API key" })).toBeInTheDocument();
    expect(geminiKeyHeaders()).toEqual({});
  });

  it("synchronizes the header and admin key controls after a save", () => {
    const adminKeyChanged = vi.fn();
    render(
      <>
        <ApiKeyPopover />
        <ApiKeyPopover onKeyChanged={adminKeyChanged} />
      </>,
    );
    fireEvent.click(screen.getAllByRole("button", { name: "Add a Google AI Studio API key" })[0]);
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: VALID_KEY } });
    fireEvent.click(screen.getByRole("button", { name: "Done" }));

    expect(screen.getAllByText("AI Studio Key Set")).toHaveLength(2);
    expect(adminKeyChanged).toHaveBeenCalledTimes(1);
  });
});
