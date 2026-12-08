import { PublicClientApplication, LogLevel } from '@azure/msal-browser';

export const msalConfig = {
  auth: {
    clientId: import.meta.env.VITE_AZURE_CLIENT_ID || '',
    // "organizations" lets a user from ANY Azure AD tenant sign in, which is
    // required for a multi-tenant SaaS offer. Pinning a single tenant id here
    // rejects every external customer with AADSTS90072.
    authority: `https://login.microsoftonline.com/${import.meta.env.VITE_AZURE_TENANT_ID || 'organizations'}`,
    redirectUri: import.meta.env.VITE_AZURE_REDIRECT_URI || 'http://localhost:5174',
    postLogoutRedirectUri: import.meta.env.VITE_AZURE_REDIRECT_URI || 'http://localhost:5174',
    navigateToLoginRequestUrl: false,
  },
  cache: {
    cacheLocation: 'localStorage',
    storeAuthStateInCookie: true,
  },
  system: {
    loggerOptions: {
      loggerCallback: (level, message, containsPii) => {
        if (containsPii) return;
        if (level === 0) console.error('[MSAL]', message); // errors only
      },
      logLevel: LogLevel.Error,
    },
  },
};

// Only use basic scopes for login — avoids admin-consent failures during auth.
// The management API token is acquired separately when making API calls.
export const loginRequest = {
  scopes: ['openid', 'profile', 'email', 'User.Read'],
};

// Separate request for Azure Management API — acquired silently after login
export const managementRequest = {
  scopes: ['https://management.azure.com/user_impersonation'],
};

/**
 * Microsoft Graph, purely to turn directory object ids into people's names.
 *
 * Azure's role-assignment API returns object ids and never names, so without
 * this every security screen shows GUIDs. Graph is a different audience from
 * Azure Resource Manager and will not accept the management token, which is why
 * this is a second request rather than an extra scope on the first.
 *
 * `Directory.Read.All` is admin-consented in most tenants. That is deliberate:
 * asking for it at login would block sign-in for everyone whose administrator
 * has not granted it, so it is requested only when a security page needs it and
 * the page degrades to object ids when it is refused.
 */
export const graphRequest = {
  scopes: ['https://graph.microsoft.com/Directory.Read.All'],
};

// Requested only from Azure Billing's explicit Connect Microsoft action.
// Graph and ARM tokens have different audiences and are never interchanged.
// Read-only access for the SharePoint PO library picker. Kept separate from
// billingFilesRequest so the admin approves only "read SharePoint sites".
export const poLibraryRequest = {
  scopes: ['https://graph.microsoft.com/Sites.Read.All'],
};

// Read-only Outlook access for customer mail insights (approvals, BOQs, reasons
// for bill changes). Needs admin approval once in tenants without user consent.
export const mailRequest = {
  scopes: ['https://graph.microsoft.com/Mail.Read'],
};

export const billingFilesRequest = {
  scopes: ['https://graph.microsoft.com/User.Read', 'https://graph.microsoft.com/Files.ReadWrite.All', 'https://graph.microsoft.com/Sites.Read.All'],
};

// @azure/msal-react v5: pass uninitialized instance — MsalProvider calls initialize() internally
export const msalInstance = new PublicClientApplication(msalConfig);
