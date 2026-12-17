import { Component, type ReactNode } from "react";

import { Alert, Button } from "../../ui";

// A malformed import must never unmount the roster or native customer forms.
export class HistoryBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <Alert
        variant="warning"
        title="Imported history could not be displayed"
        action={<Button onClick={() => this.setState({ failed: false })}>Retry imported history</Button>}
      >
        Current customer records are still available.
      </Alert>
    );
  }
}
