import SideNavigation, {
  SideNavigationProps,
} from "@cloudscape-design/components/side-navigation";
import { useNavigate } from "react-router";
import { useAuth } from "../contexts/AuthProvider";

// Player-facing items (team-code sessions own + play a team).
const playerItems: SideNavigationProps.Item[] = [
  { type: "link", text: "My Team", href: "/team" },
  { type: "link", text: "Play a match", href: "/play" },
  { type: "link", text: "History & standings", href: "/history" },
  { type: "link", text: "Deploy your agents", href: "/deploy-agents" },
];

// Admin-facing items (Cognito sessions run tournaments; they don't play).
const adminItems: SideNavigationProps.Item[] = [
  { type: "link", text: "Admin", href: "/admin" },
  { type: "link", text: "History & standings", href: "/history" },
];

const communityItems: SideNavigationProps.Item[] = [
  { type: "divider" },
  { type: "link", text: "Community Blog", href: "https://blog.awsaicommunity.org/", external: true },
  { type: "link", text: "Community Discord", href: "https://discord.com/invite/FrEUMsZrAZ", external: true },
  { type: "link", text: "Community GitHub", href: "https://github.com/aws-ai-community", external: true },
];

// Kept exported for existing tests referencing the full item list.
export const navigationItems: SideNavigationProps.Item[] = [
  { type: "link", text: "Home", href: "/" },
  ...playerItems,
  ...communityItems,
];

export default function NavigationPanel() {
  const { sessionKind } = useAuth();
  const navigate = useNavigate();

  const home: SideNavigationProps.Item = { type: "link", text: "Home", href: "/" };
  const roleItems = sessionKind === "admin" ? adminItems : playerItems;
  const items: SideNavigationProps.Item[] = [home, ...roleItems, ...communityItems];

  return (
    <SideNavigation
      header={{ text: "Agentic Football - Community Edition", href: "/" }}
      items={items}
      // Cloudscape renders items as real <a href> links; without this handler a
      // click triggers a FULL PAGE RELOAD. That reload re-runs AuthProvider init
      // and (before this fix) could bounce a valid player session back to the
      // login page. Intercept internal links and navigate client-side instead;
      // let external links (community) and modified clicks behave normally.
      onFollow={(e) => {
        const href = e.detail.href;
        if (e.detail.external || !href || href.startsWith("http")) return;
        e.preventDefault();
        navigate(href);
      }}
    />
  );
}
