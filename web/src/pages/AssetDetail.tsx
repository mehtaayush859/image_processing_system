import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import type { Asset, ScanReport } from "@/api/client";
import {
  useAsset,
  useAssetImage,
  useDeleteAsset,
  useRequestReview,
  useScanReport,
} from "@/api/hooks";
import { BlobImage, saveBlob } from "@/components/BlobImage";
import { Alert, ErrorAlert } from "@/components/ui/Alert";
import { Badge, StatusBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { Spinner } from "@/components/ui/Spinner";
import { formatBytes, formatDate, formatPercent } from "@/lib/format";

const SCANNED = new Set(["ready", "quarantined"]);
// Why a file was rejected, and what the owner can do about it.
const REJECTED: Record<string, string> = {
  processing_failed:
    "Processing didn't finish in time. Upload the same file again to retry, or try a smaller image.",
  payload_too_large: "The image is too large (dimensions or pixel count). Try a smaller version.",
  corrupt_image: "The file is damaged or isn't a complete image.",
  unsupported_format: "Only JPEG, PNG and WebP images are accepted.",
};
const LINK_BUTTON =
  "inline-flex h-10 items-center rounded-full border border-line bg-surface px-5 text-sm font-semibold hover:border-line-strong";

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[8rem_1fr] gap-3 py-2 text-sm">
      <dt className="text-subtle">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </div>
  );
}

function Details({ asset }: { asset: Asset }) {
  return (
    <dl className="divide-y divide-line">
      <Row label="Status">
        <StatusBadge status={asset.status} />
        {asset.status_reason && (
          <span className="ml-2 text-muted">({asset.status_reason.replaceAll("_", " ")})</span>
        )}
      </Row>
      <Row label="Format">{asset.source_format.toUpperCase()} → PNG</Row>
      <Row label="Dimensions">
        {asset.width && asset.height ? `${String(asset.width)} × ${String(asset.height)}` : "—"}
      </Row>
      <Row label="Size">{formatBytes(asset.size_bytes)}</Row>
      <Row label="Captured">{formatDate(asset.captured_at, true)}</Row>
      <Row label="Uploaded">{formatDate(asset.created_at, true)}</Row>
      <Row label="ID">
        <code className="font-mono text-xs">{asset.id}</code>
      </Row>
    </dl>
  );
}

function ScanCard({ report }: { report: ScanReport }) {
  const clean = report.verdict === "clean";
  return (
    <Card className="p-5">
      <div className="flex items-center justify-between gap-3">
        <h2 className="font-semibold">Injection scan</h2>
        <Badge tone={clean ? "ok" : "warn"}>{clean ? "Clean" : "Quarantined"}</Badge>
      </div>
      <p className="mt-1 text-sm text-muted">
        Risk {formatPercent(report.risk_score)} · scanner {report.scanner_version}
      </p>
      {report.findings.length > 0 ? (
        <ul className="mt-4 flex flex-col gap-3">
          {report.findings.map((f, i) => (
            <li key={`${f.rule}-${String(i)}`} className="rounded-xl border border-line p-3">
              <p className="text-sm font-semibold">
                {f.rule.replaceAll("_", " ")}{" "}
                <span className="font-normal text-subtle">
                  in {f.source} · {formatPercent(f.score)}
                </span>
              </p>
              {/* Untrusted text from the image: shown as text, never as markup or a link. */}
              <p className="mt-2 text-xs text-subtle">Text found in the image (untrusted):</p>
              <pre className="mt-1 whitespace-pre-wrap break-words rounded-lg bg-canvas p-2 font-mono text-xs">
                {f.excerpt}
              </pre>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-3 text-sm">No hidden instructions were found.</p>
      )}
      {!clean && <Review report={report} />}
    </Card>
  );
}

function Review({ report }: { report: ScanReport }) {
  const request = useRequestReview(report.asset_id);
  if (report.review_requested_at) {
    return (
      <p className="mt-4 text-sm text-muted">
        Review requested {formatDate(report.review_requested_at, true)}. The image is scanned again;
        if it comes back clean, it becomes ready.
      </p>
    );
  }
  return (
    <div className="mt-4 flex flex-col gap-3 border-t border-line pt-4">
      <p className="text-sm text-muted">
        Think this is a mistake, for example an ordinary screenshot? Ask for a review.
      </p>
      {request.isError && <ErrorAlert error={request.error} />}
      <div>
        <Button
          variant="secondary"
          busy={request.isPending}
          onClick={() => {
            request.mutate();
          }}
        >
          Request review
        </Button>
      </div>
    </div>
  );
}

export function AssetDetail() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const asset = useAsset(id);
  const scan = useScanReport(id, SCANNED.has(asset.data?.status ?? ""));
  const image = useAssetImage(asset.data);
  const remove = useDeleteAsset();
  const [confirming, setConfirming] = useState(false);

  if (asset.isPending) {
    return (
      <div className="flex justify-center py-12">
        <Spinner label="Loading image…" />
      </div>
    );
  }
  if (asset.isError) {
    return (
      <div className="flex flex-col gap-4">
        <ErrorAlert error={asset.error} title="Can't open this image" />
        <Link to="/" className="text-sm font-semibold text-accent hover:underline">
          ← Back to your images
        </Link>
      </div>
    );
  }
  const data = asset.data;
  const blob = image.data;
  return (
    <>
      <Link to="/" className="text-sm font-semibold text-accent hover:underline">
        ← Your images
      </Link>
      <div className="mt-4 grid gap-6 lg:grid-cols-[3fr_2fr]">
        <Card className="overflow-hidden">
          <div className="grid min-h-72 place-items-center bg-canvas">
            {blob ? (
              <BlobImage
                blob={image.data}
                alt="Your uploaded image"
                className="max-h-[70vh] w-auto"
              />
            ) : data.status === "received" ? (
              <Spinner label="Scanning…" />
            ) : (
              <p className="p-8 text-center text-sm text-muted">
                {data.status === "quarantined"
                  ? "Quarantined images are never served. The scan report explains why."
                  : data.status === "rejected"
                    ? (REJECTED[data.status_reason ?? ""] ?? "This file could not be processed.")
                    : "Loading preview…"}
              </p>
            )}
          </div>
        </Card>
        <div className="flex flex-col gap-4">
          <Card className="p-5">
            <Details asset={data} />
            <div className="mt-4 flex flex-wrap gap-2">
              {blob && (
                <Button
                  onClick={() => {
                    saveBlob(blob, `${data.id}.png`);
                  }}
                >
                  Download clean PNG
                </Button>
              )}
              {data.status === "ready" && (
                <>
                  <Link to={`/search?similar=${data.id}`} className={LINK_BUTTON}>
                    Find similar
                  </Link>
                  <Link to={`/tools?asset=${data.id}`} className={LINK_BUTTON}>
                    Transform
                  </Link>
                </>
              )}
              <Button
                variant="ghost"
                onClick={() => {
                  setConfirming(true);
                }}
              >
                Delete
              </Button>
            </div>
          </Card>
          {scan.data && <ScanCard report={scan.data} />}
          {scan.isError && <ErrorAlert error={scan.error} title="Can't load the scan report" />}
          {data.status === "received" && (
            <Alert tone="info">This page updates by itself when the scan finishes.</Alert>
          )}
        </div>
      </div>
      <Dialog
        open={confirming}
        title="Delete this image?"
        onClose={() => {
          setConfirming(false);
        }}
      >
        <p className="text-sm text-muted">
          The image, its scan report and its search entry are deleted. This can't be undone.
        </p>
        {remove.isError && (
          <div className="mt-3">
            <ErrorAlert error={remove.error} />
          </div>
        )}
        <div className="mt-6 flex justify-end gap-2">
          <Button
            variant="secondary"
            onClick={() => {
              setConfirming(false);
            }}
          >
            Cancel
          </Button>
          <Button
            variant="danger"
            busy={remove.isPending}
            onClick={() => {
              remove.mutate(data.id, { onSuccess: () => void navigate("/", { replace: true }) });
            }}
          >
            Delete image
          </Button>
        </div>
      </Dialog>
    </>
  );
}
