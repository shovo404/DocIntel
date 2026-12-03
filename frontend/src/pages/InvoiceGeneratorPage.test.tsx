import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { InvoiceGeneratorPage } from "./InvoiceGeneratorPage";

describe("InvoiceGeneratorPage", () => {
  it("updates the live total from shipped quantities and tolerates invalid in-progress prices", () => {
    render(<InvoiceGeneratorPage />);

    fireEvent.change(screen.getAllByLabelText(/Company \/ name/)[0], {
      target: { value: "Northwind Supply" },
    });
    fireEvent.change(screen.getAllByLabelText(/Company \/ name/)[1], {
      target: { value: "Example Customer" },
    });
    fireEvent.change(screen.getByLabelText("Item 1 description"), {
      target: { value: "Industrial equipment" },
    });
    fireEvent.change(screen.getByLabelText("Item 1 ordered quantity"), {
      target: { value: "3" },
    });
    fireEvent.change(screen.getByLabelText("Item 1 shipped quantity"), {
      target: { value: "2" },
    });
    fireEvent.change(screen.getByLabelText("Item 1 unit price"), {
      target: { value: "100.00" },
    });

    expect(screen.getByTestId("invoice-preview-total")).toHaveTextContent("$200.00");
    expect(screen.getByText("Northwind Supply")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Item 1 unit price"), {
      target: { value: "invalid" },
    });
    expect(screen.getByTestId("invoice-preview-total")).toHaveTextContent("$0.00");
  });
});
