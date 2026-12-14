import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { DeveloperHub } from "./DeveloperHub";

const choose = (name: RegExp) => screen.getByRole("button", { name });
const panel = (name: string) => within(screen.getByRole("region", { name }));

it("shows the REST routes first, and switches panels from the cards", async () => {
  const user = userEvent.setup();
  render(<DeveloperHub />);
  expect(choose(/^REST API/)).toHaveAttribute("aria-pressed", "true");
  expect(panel("REST API").getByText("POST /v1/search")).toBeInTheDocument();

  await user.click(choose(/^gRPC/));
  expect(choose(/^gRPC/)).toHaveAttribute("aria-pressed", "true");
  expect(choose(/^REST API/)).toHaveAttribute("aria-pressed", "false");
  expect(panel("gRPC").getByText("ImageService.Transform")).toBeInTheDocument();
  expect(screen.queryByText("POST /v1/search")).not.toBeInTheDocument();
});

it("lists the MCP tools, and only the image-making ones ask first", async () => {
  const user = userEvent.setup();
  render(<DeveloperHub />);
  await user.click(choose(/^MCP server/));
  const mcp = panel("MCP server");
  expect(mcp.getAllByRole("listitem")).toHaveLength(6);
  expect(mcp.getAllByText("Read-only")).toHaveLength(4);
  for (const tool of ["transform_image", "make_thumbnail"]) {
    expect(within(mcp.getByText(tool).closest("li") as HTMLElement).getByText("Asks first"));
  }
});
