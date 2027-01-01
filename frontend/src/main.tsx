import "./index.css";
import "./glass.css";
import { loadLanguage } from "./i18n";

// The modules behind app.tsx call t() while they load: the language comes first.
void loadLanguage().then(() => import("./app"));
