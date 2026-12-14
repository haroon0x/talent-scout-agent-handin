import {
  ComposerPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  type TextMessagePartProps,
} from "@assistant-ui/react";
import type { StartRequest } from "../types";
import { RunCard } from "./RunCard";

function AssistantText({ text }: TextMessagePartProps) {
  const paragraphs = text.split(/\n{2,}/).filter((part) => part.trim());
  return (
    <>
      {paragraphs.map((paragraph, index) => (
        <p className="assistant-copy" key={index}>
          {paragraph}
        </p>
      ))}
    </>
  );
}

function UserText({ text }: TextMessagePartProps) {
  return <p className="user-copy">{text}</p>;
}

function RequestPart({ data }: { data: StartRequest }) {
  return (
    <div className="request-part">
      <p className="request-role">{data.role}</p>
      <p className="request-location">{data.location}</p>
      {data.details && <p className="request-details">{data.details}</p>}
      {(data.min_postings !== undefined ||
        data.max_tool_calls !== undefined) && (
        <p className="request-limits">
          {data.min_postings !== undefined && (
            <span>min {data.min_postings} postings</span>
          )}
          {data.max_tool_calls !== undefined && (
            <span>cap {data.max_tool_calls} calls</span>
          )}
        </p>
      )}
    </div>
  );
}

const MESSAGE_COMPONENTS = {
  Text: AssistantText,
  data: {
    by_name: {
      request: RequestPart,
      run: RunCard,
    },
  },
};

const USER_COMPONENTS = {
  Text: UserText,
  data: {
    by_name: {
      request: RequestPart,
    },
  },
};

function ChatMessage() {
  return (
    <MessagePrimitive.Root className="message">
      <MessagePrimitive.If user>
        <div className="user-message">
          <p className="message-label">You</p>
          <MessagePrimitive.Parts
            components={USER_COMPONENTS}
            unstable_showEmptyOnNonTextEnd={false}
          />
        </div>
      </MessagePrimitive.If>
      <MessagePrimitive.If assistant>
        <div className="assistant-message">
          <MessagePrimitive.Parts
            components={MESSAGE_COMPONENTS}
            unstable_showEmptyOnNonTextEnd={false}
          />
        </div>
      </MessagePrimitive.If>
    </MessagePrimitive.Root>
  );
}

interface ChatThreadProps {
  busy: boolean;
  starting: boolean;
  paused: boolean;
  answerError: string | null;
  composerNotice: string | null;
  connectionError: string | null;
  onRetryConnection: () => void;
}

export function ChatThread({
  busy,
  starting,
  paused,
  answerError,
  composerNotice,
  connectionError,
  onRetryConnection,
}: ChatThreadProps) {
  const placeholder = paused
    ? "Type your answer…"
    : starting
      ? "Starting the run…"
      : busy
        ? "A run is in progress…"
        : "Describe the hire: role, market, and requirements…";

  return (
    <section className="chat-panel" aria-label="Scouting conversation">
      <ThreadPrimitive.Root className="thread">
        <ThreadPrimitive.Viewport className="thread-viewport" autoScroll>
          <div className="thread-inner">
            <ThreadPrimitive.Messages components={{ Message: ChatMessage }} />
          </div>
        </ThreadPrimitive.Viewport>
      </ThreadPrimitive.Root>

      <div className="composer-shell">
        {(connectionError || answerError) && (
          <div className="composer-alert" role="alert">
            <span>{connectionError ?? answerError}</span>
            {connectionError && (
              <button
                type="button"
                className="text-button"
                onClick={onRetryConnection}
              >
                Retry
              </button>
            )}
          </div>
        )}
        {composerNotice && (
          <p className="composer-notice" role="status">
            {composerNotice}
          </p>
        )}
        <ComposerPrimitive.Root className="composer">
          <ComposerPrimitive.Input
            className="composer-input"
            placeholder={placeholder}
            minRows={2}
            maxRows={8}
            submitMode="enter"
            aria-label={
              paused ? "Answer the question" : "Describe the hiring request"
            }
          />
          <div className="composer-bar">
            <p className="composer-hint">
              {paused
                ? "Answer the question above. Enter sends."
                : "Enter sends · Shift + Enter adds a line · Example: Senior Data Analyst in Austin — SQL, Python, hybrid."}
            </p>
            <ComposerPrimitive.Send className="button button-send">
              Send
              <span aria-hidden="true" className="button-arrow">→</span>
            </ComposerPrimitive.Send>
          </div>
        </ComposerPrimitive.Root>
      </div>
    </section>
  );
}
