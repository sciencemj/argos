import { Navigate } from "react-router";

/** `/` (v0.3): the Today companion, whose chat is the main chat. */
export function HomeRedirect() {
  return <Navigate to="/today" replace />;
}
