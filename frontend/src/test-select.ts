import { fireEvent, screen } from "@testing-library/react";

/** Picks `option` in the SelectMenu labelled `name`. */
export async function pickOption(name: string, option: string) {
  fireEvent.click(screen.getByRole("button", { name }));
  fireEvent.click(
    await screen.findByRole("option", { name: new RegExp(option) }),
  );
}
