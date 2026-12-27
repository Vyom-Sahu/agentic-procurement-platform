import { Navigate, Route, Routes } from "react-router-dom";

import { AuthProvider } from "./auth/AuthContext";
import { RequireApprover, RequireUser } from "./auth/guards";
import { Shell } from "./components/Shell";
import { ApprovalDetail } from "./pages/ApprovalDetail";
import { ApprovalsQueue } from "./pages/ApprovalsQueue";
import { LoginPage } from "./pages/LoginPage";
import { RequestCreate } from "./pages/RequestCreate";
import { RequestDetail } from "./pages/RequestDetail";
import { RequestsList } from "./pages/RequestsList";

export function App() {
  return (
    <AuthProvider>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route element={<RequireUser />}>
          <Route element={<Shell />}>
            <Route path="/requests" element={<RequestsList />} />
            <Route path="/requests/new" element={<RequestCreate />} />
            <Route path="/requests/:id" element={<RequestDetail />} />
            <Route element={<RequireApprover />}>
              <Route path="/approvals" element={<ApprovalsQueue />} />
              <Route path="/approvals/:id" element={<ApprovalDetail />} />
            </Route>
            <Route path="*" element={<Navigate to="/requests" replace />} />
          </Route>
        </Route>
      </Routes>
    </AuthProvider>
  );
}
