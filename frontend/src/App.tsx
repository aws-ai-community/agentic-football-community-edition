import { useState } from 'react';
import { Routes, Route, Navigate, useNavigate, useLocation } from 'react-router';
import AppLayout from '@cloudscape-design/components/app-layout';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';
import Box from '@cloudscape-design/components/box';
import SpaceBetween from '@cloudscape-design/components/space-between';
import FormField from '@cloudscape-design/components/form-field';
import Input from '@cloudscape-design/components/input';
import Button from '@cloudscape-design/components/button';
import Alert from '@cloudscape-design/components/alert';
import TopNavigation from '@cloudscape-design/components/top-navigation';
import {
  CognitoUserPool,
  CognitoUser,
  AuthenticationDetails,
} from 'amazon-cognito-identity-js';
import Tabs from '@cloudscape-design/components/tabs';
import { ThemeProvider, useTheme } from './components/ThemeProvider';
import { AuthProvider, useAuth } from './contexts/AuthProvider';
import { ProfileProvider, useProfile } from './contexts/ProfileContext';
import NavigationPanel from './components/NavigationPanel';
import { ProfilePage } from './components/ProfilePage';
import { AgentDeploymentGuide } from './components/AgentDeploymentGuide';
import { TeamPageContainer } from './components/TeamPageContainer';
import { MatchSetupContainer } from './components/MatchSetupContainer';
import { HistoryStandingsContainer } from './components/HistoryStandingsContainer';
import { AdminConsoleContainer } from './components/AdminConsoleContainer';
import { PublicLeaderboard } from './components/PublicLeaderboard';
import { GUIDE_ROUTE } from './content/agentDeploymentGuide';
import { getConfig } from './config';
import { afApi } from './services/afApi';

/** Admin sign-in: Cognito email + password. */
function AdminLoginForm() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [isLoading, setIsLoading] = useState(false);

  const handleLogin = () => {
    setError('');
    setIsLoading(true);

    const config = getConfig();
    if (!config) {
      setError('Application configuration not loaded. Please refresh.');
      setIsLoading(false);
      return;
    }

    const pool = new CognitoUserPool({
      UserPoolId: config.Auth.Cognito.userPoolId,
      ClientId: config.Auth.Cognito.userPoolClientId,
    });
    const cognitoUser = new CognitoUser({ Username: email, Pool: pool });
    const authDetails = new AuthenticationDetails({ Username: email, Password: password });

    cognitoUser.authenticateUser(authDetails, {
      onSuccess: () => { setIsLoading(false); window.location.reload(); },
      onFailure: (err) => {
        setIsLoading(false);
        setError(err.message || 'Authentication failed. Please try again.');
      },
      newPasswordRequired: () => {
        setIsLoading(false);
        setError('Password change required. Please contact your administrator.');
      },
    });
  };

  return (
    <form onSubmit={(e) => { e.preventDefault(); handleLogin(); }}>
      <SpaceBetween size="l">
        {error && <Alert type="error" dismissible onDismiss={() => setError('')}>{error}</Alert>}
        <FormField label="Email" description="Tournament administrators sign in here.">
          <Input type="email" value={email} onChange={({ detail }) => setEmail(detail.value)}
            placeholder="admin@example.com" ariaLabel="Email" />
        </FormField>
        <FormField label="Password">
          <Input type="password" value={password} onChange={({ detail }) => setPassword(detail.value)}
            placeholder="Enter your password" ariaLabel="Password" />
        </FormField>
        <Button variant="primary" formAction="submit" loading={isLoading} fullWidth>Sign in as admin</Button>
      </SpaceBetween>
    </form>
  );
}

/** Player sign-in: exchange a team code for a scoped session (no username/password). */
function PlayerLoginForm() {
  const { loginWithTeamCode } = useAuth();
  const navigate = useNavigate();
  const [teamCode, setTeamCode] = useState('');
  const [error, setError] = useState('');
  const [isLoading, setIsLoading] = useState(false);

  const handleLogin = async () => {
    const code = teamCode.trim();
    if (!code) { setError('Enter your team code.'); return; }
    setError('');
    setIsLoading(true);
    try {
      const { token, team } = await afApi.login(code);
      // Establish the player session in-app: this flips isAuthenticated, so
      // AppContent re-renders the authenticated app. No full-page reload (which
      // could race the localStorage write or be shadowed by a Cognito session).
      loginWithTeamCode({ token, team });
      navigate('/team', { replace: true });
    } catch (e: any) {
      setIsLoading(false);
      setError(e?.status === 401 ? 'Invalid team code.' : (e?.message || 'Login failed. Please try again.'));
    }
  };

  return (
    <form onSubmit={(e) => { e.preventDefault(); handleLogin(); }}>
      <SpaceBetween size="l">
        {error && <Alert type="error" dismissible onDismiss={() => setError('')}>{error}</Alert>}
        <FormField
          label="Team code"
          description="Players join with the team code from their tournament admin — no password needed.">
          <Input value={teamCode} onChange={({ detail }) => setTeamCode(detail.value.trim())}
            placeholder="Paste your team code" ariaLabel="Team code" />
        </FormField>
        <Button variant="primary" formAction="submit" loading={isLoading} fullWidth>Join with team code</Button>
      </SpaceBetween>
    </form>
  );
}

function LoginPage() {
  return (
    <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '100vh' }}>
      <div style={{ width: '100%', maxWidth: '440px', padding: '0 16px' }}>
        <SpaceBetween size="l">
          <Box textAlign="center" margin={{ bottom: 'l' }}>
            <Box variant="h1" fontSize="heading-xl">Agentic Football</Box>
            <Box variant="p" color="text-body-secondary">Community Edition</Box>
          </Box>
          <Container header={<Header variant="h2">Sign in</Header>}>
            <Tabs
              tabs={[
                { id: 'player', label: 'Player (team code)', content: <PlayerLoginForm /> },
                { id: 'admin', label: 'Admin', content: <AdminLoginForm /> },
              ]}
            />
          </Container>
        </SpaceBetween>
      </div>
    </div>
  );
}

function HomePage() {
  const { sessionKind } = useAuth();
  return (
    <SpaceBetween size="l">
      {sessionKind === 'admin' && (
        <Alert type="info" header="Admins run tournaments, players run teams">
          You’re signed in as an administrator. Admins create tournaments and mint team codes
          (see <b>Admin</b>). Teams are owned by <b>players</b>, who sign in with a team code and
          manage their own squad. To play as a team, sign out and use the “Player (team code)” tab.
        </Alert>
      )}
      <Container header={<Header variant="h1">Agentic Football Community Edition</Header>}>
        <Box variant="p">Welcome to Agentic Football - Community Edition</Box>
      </Container>
    </SpaceBetween>
  );
}

function TopBar() {
  const navigate = useNavigate();
  const { user, signOut, sessionKind } = useAuth();
  const { mode, toggleTheme } = useTheme();
  const { profile } = useProfile();

  const themeLabel = mode === 'light' ? 'Dark mode' : 'Light mode';
  const displayLabel = profile?.displayName || user?.email || '';

  // Profile (change password) is a Cognito/admin concept; players use a team code.
  const menuItems: Array<{ id: string; text: string }> = [];
  if (sessionKind === 'admin') menuItems.push({ id: 'profile', text: 'Profile' });
  menuItems.push({ id: 'theme', text: themeLabel });
  menuItems.push({ id: 'signout', text: 'Sign Out' });

  return (
    <TopNavigation
      identity={{
        href: '/',
        title: 'Agentic Football - Community Edition',
        // Client-side nav — avoid a full reload when the title is clicked.
        onFollow: (e) => { e.preventDefault(); navigate('/'); },
      }}
      utilities={[
        {
          type: 'menu-dropdown',
          text: displayLabel,
          description: sessionKind === 'player' ? 'Team' : (profile?.avatar ? undefined : user?.email),
          iconName: 'user-profile',
          items: menuItems,
          onItemClick: ({ detail }) => {
            switch (detail.id) {
              case 'profile':
                navigate('/profile');
                break;
              case 'theme':
                toggleTheme();
                break;
              case 'signout':
                signOut();
                break;
            }
          },
        },
      ]}
    />
  );
}

function AuthenticatedApp() {
  return (
    <ProfileProvider>
      <div id="h">
        <TopBar />
      </div>
      <AppLayout
        headerSelector="#h"
        navigation={<NavigationPanel />}
        toolsHide={true}
        content={
          <Routes>
            <Route path="/" element={<HomePage />} />
            <Route path="/profile" element={<ProfilePage />} />
            <Route path="/team" element={<TeamPageContainer />} />
            <Route path="/play" element={<MatchSetupContainer />} />
            <Route path="/history" element={<HistoryStandingsContainer />} />
            <Route path="/admin" element={<AdminConsoleContainer />} />
            <Route path={GUIDE_ROUTE} element={<AgentDeploymentGuide />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        }
      />
    </ProfileProvider>
  );
}

function AppContent() {
  const { isAuthenticated, isLoading } = useAuth();
  const location = useLocation();

  // Public routes render without a session (e.g. the shareable leaderboard link).
  // Matched before the auth gate so /e/:slug works logged-out.
  if (location.pathname.startsWith('/e/')) {
    return (
      <Routes>
        <Route path="/e/:slug" element={<PublicLeaderboard />} />
        <Route path="/e/:slug/*" element={<PublicLeaderboard />} />
      </Routes>
    );
  }

  if (isLoading) {
    return (
      <Box margin={{ top: 'xxxl' }} textAlign="center">
        <Box variant="p">Loading...</Box>
      </Box>
    );
  }

  if (!isAuthenticated) {
    return <LoginPage />;
  }

  return <AuthenticatedApp />;
}

export default function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <AppContent />
      </AuthProvider>
    </ThemeProvider>
  );
}
