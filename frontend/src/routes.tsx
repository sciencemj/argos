import { Navigate, type RouteObject } from "react-router";
import { QuickCommand } from "./commandBar";
import { Shell } from "./layout/Shell";
import { WindowFrame } from "./layout/WindowFrame";
import { ActivityPage } from "./pages/ActivityPage";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { ReviewPage } from "./pages/ReviewPage";
import { SettingsPage } from "./pages/SettingsPage";
import { SpacePage } from "./pages/SpacePage";
import { TodayPage } from "./pages/TodayPage";
import { SetupPage } from "./setup";

export const routes: RouteObject[] = [
  { path: "quick", element: <QuickCommand /> },
  {
    element: <WindowFrame />,
    children: [
      { path: "setup", element: <SetupPage /> },
      {
        element: <Shell />,
        children: [
          { index: true, element: <Navigate to="/today" replace /> },
          { path: "today", element: <TodayPage /> },
          { path: "s/:spaceId", element: <SpacePage /> },
          { path: "activity", element: <ActivityPage /> },
          { path: "approvals", element: <ApprovalsPage /> },
          { path: "review", element: <ReviewPage /> },
          { path: "settings", element: <SettingsPage /> },
          { path: "*", element: <Navigate to="/today" replace /> },
        ],
      },
    ],
  },
];
