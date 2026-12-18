import { useState, type SyntheticEvent } from "react";
import { Link, useSearchParams } from "react-router";

import { useAsset, useAssetImage, useTransform } from "@/api/hooks";
import { PageHeader } from "@/components/AppShell";
import { BlobImage, saveBlob } from "@/components/BlobImage";
import { Alert, ErrorAlert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Input } from "@/components/ui/Field";
import { Spinner } from "@/components/ui/Spinner";
import { isUlid } from "@/lib/ids";
import {
  DEFAULT_THUMBNAIL_SIDE,
  describeStep,
  MAX_STEPS,
  parseSide,
  toSpec,
  type Step,
} from "@/lib/transform";

const QUICK_STEPS: { label: string; step: Step }[] = [
  { label: "Rotate right", step: { op: "rotate", degrees_cw: 90 } },
  { label: "Rotate left", step: { op: "rotate", degrees_cw: 270 } },
  { label: "Rotate 180°", step: { op: "rotate", degrees_cw: 180 } },
  { label: "Flip horizontally", step: { op: "flip", axis: "horizontal" } },
  { label: "Flip vertically", step: { op: "flip", axis: "vertical" } },
  { label: "Grayscale", step: { op: "grayscale" } },
];

/**
 * Transform or thumbnail an image: one of the user's ready images (`?asset=<id>`) or a local
 * file. Stateless: the result is only shown and downloaded, never added to the library.
 */
export function Tools() {
  const [params] = useSearchParams();
  const assetParam = params.get("asset");
  const badLink = assetParam !== null && !isUlid(assetParam);
  return (
    <>
      <PageHeader
        title="Tools"
        description="Rotate, flip, resize, grayscale or thumbnail an image. Results are PNGs with metadata removed; nothing is saved to your library."
      />
      {isUlid(assetParam) ? (
        <FromAsset id={assetParam} />
      ) : (
        <>
          {badLink && (
            <div className="mb-4">
              <Alert tone="warn">That image link is not valid. Choose a file instead.</Alert>
            </div>
          )}
          <FromFile />
        </>
      )}
    </>
  );
}

function FromAsset({ id }: { id: string }) {
  const asset = useAsset(id);
  const image = useAssetImage(asset.data);
  if (asset.isError || image.isError) {
    return <ErrorAlert error={asset.error ?? image.error} title="Can't open this image" />;
  }
  if (asset.data && asset.data.status !== "ready") {
    return <Alert tone="warn">Only ready images can be transformed.</Alert>;
  }
  if (!image.data) {
    return (
      <div className="flex justify-center py-12">
        <Spinner label="Loading image…" />
      </div>
    );
  }
  return (
    <Editor
      source={image.data}
      name={id}
      sourceLabel={
        <Link to={`/assets/${id}`} className="font-mono text-accent hover:underline">
          {id}
        </Link>
      }
    />
  );
}

function FromFile() {
  const [file, setFile] = useState<File | null>(null);
  return (
    <div className="flex flex-col gap-6">
      <Card className="p-5">
        <label htmlFor="tools-file" className="text-sm font-medium">
          Choose an image (JPEG, PNG or WebP)
        </label>
        <input
          id="tools-file"
          type="file"
          accept="image/jpeg,image/png,image/webp"
          className="mt-2 block w-full text-sm file:mr-3 file:rounded-full file:border file:border-line file:bg-surface file:px-4 file:py-2 file:text-sm file:font-semibold"
          onChange={(e) => {
            setFile(e.target.files?.[0] ?? null);
          }}
        />
        <p className="mt-2 text-xs text-subtle">
          The file is sent to the server to be transformed and is not stored.
        </p>
      </Card>
      {file && (
        <Editor
          key={`${file.name}-${String(file.size)}-${String(file.lastModified)}`}
          source={file}
          name={file.name.replace(/\.[^.]*$/, "") || "image"}
          sourceLabel={file.name}
        />
      )}
    </div>
  );
}

function Editor({
  source,
  name,
  sourceLabel,
}: {
  source: Blob;
  name: string;
  sourceLabel: React.ReactNode;
}) {
  const [steps, setSteps] = useState<Step[]>([]);
  const [width, setWidth] = useState("");
  const [height, setHeight] = useState("");
  const [thumbnail, setThumbnail] = useState(false);
  const [thumbSide, setThumbSide] = useState(String(DEFAULT_THUMBNAIL_SIDE));
  const transform = useTransform();
  const { reset } = transform;
  const full = steps.length >= MAX_STEPS;
  const resize = { width: parseSide(width), height: parseSide(height) };
  const thumbBox = parseSide(thumbSide);

  function edit(next: Step[]) {
    setSteps(next);
    reset(); // a result for other steps would be misleading
  }

  function addResize(event: SyntheticEvent) {
    event.preventDefault();
    if (resize.width === null || resize.height === null || full) return;
    edit([...steps, { op: "resize", width: resize.width, height: resize.height }]);
  }

  function apply() {
    const box =
      thumbnail && thumbBox !== null ? { max_width: thumbBox, max_height: thumbBox } : null;
    transform.mutate({ source, spec: toSpec(steps, box) });
  }

  const nothingToDo = steps.length === 0 && !thumbnail;
  const result = transform.data;
  const thumb = result?.thumbnail ?? null;
  return (
    <div className="grid gap-6 lg:grid-cols-[3fr_2fr]">
      <div className="flex flex-col gap-6">
        <Card className="overflow-hidden">
          <div className="grid min-h-60 place-items-center bg-canvas">
            <BlobImage blob={source} alt="The original image" className="max-h-[50vh] w-auto" />
          </div>
          <p className="border-t border-line px-4 py-2 text-xs text-subtle">
            Original: {sourceLabel}
          </p>
        </Card>
        {result && (
          <section aria-labelledby="result-title" className="flex flex-col gap-4">
            <h2 id="result-title" className="text-lg font-semibold">
              Result
            </h2>
            <Card className="overflow-hidden">
              <div className="grid min-h-60 place-items-center bg-canvas">
                <BlobImage
                  blob={result.image}
                  alt="The transformed image"
                  className="max-h-[50vh] w-auto"
                />
              </div>
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-3">
                <p className="text-sm text-muted">
                  {result.width} × {result.height} PNG
                </p>
                <Button
                  size="sm"
                  onClick={() => {
                    saveBlob(result.image, `${name}-edited.png`);
                  }}
                >
                  Download PNG
                </Button>
              </div>
            </Card>
            {thumb && (
              <Card className="flex flex-wrap items-center gap-4 p-4">
                <BlobImage
                  blob={thumb}
                  alt="The thumbnail"
                  className="max-h-32 w-auto rounded-lg"
                />
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => {
                    saveBlob(thumb, `${name}-thumbnail.png`);
                  }}
                >
                  Download thumbnail
                </Button>
              </Card>
            )}
          </section>
        )}
      </div>

      <Card className="flex flex-col gap-5 self-start p-5">
        <section aria-labelledby="steps-title">
          <h2 id="steps-title" className="font-semibold">
            Steps
          </h2>
          <p className="mt-1 text-xs text-subtle">Applied in order, up to {MAX_STEPS}.</p>
          <div className="mt-3 flex flex-wrap gap-2">
            {QUICK_STEPS.map(({ label, step }) => (
              <Button
                key={label}
                size="sm"
                variant="secondary"
                disabled={full}
                onClick={() => {
                  edit([...steps, step]);
                }}
              >
                {label}
              </Button>
            ))}
          </div>
          <form
            onSubmit={addResize}
            className="mt-4 flex flex-wrap items-end gap-2"
            aria-label="Resize"
          >
            <Input
              label="Width"
              inputMode="numeric"
              value={width}
              onChange={(e) => {
                setWidth(e.target.value);
              }}
              error={width && resize.width === null ? "1 to 8192" : null}
            />
            <Input
              label="Height"
              inputMode="numeric"
              value={height}
              onChange={(e) => {
                setHeight(e.target.value);
              }}
              error={height && resize.height === null ? "1 to 8192" : null}
            />
            <Button
              type="submit"
              size="sm"
              variant="secondary"
              disabled={full || resize.width === null || resize.height === null}
            >
              Add resize
            </Button>
          </form>
          {steps.length > 0 ? (
            <ol className="mt-4 flex flex-col gap-2">
              {steps.map((step, i) => {
                const label = `${String(i + 1)}. ${describeStep(step)}`;
                return (
                  <li
                    // Steps can repeat, so the position is part of the key.
                    key={`${String(i)}-${JSON.stringify(step)}`}
                    className="flex items-center justify-between gap-2 rounded-xl border border-line px-3 py-2 text-sm"
                  >
                    {label}
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label={`Remove step ${label}`}
                      onClick={() => {
                        edit(steps.filter((_, j) => j !== i));
                      }}
                    >
                      Remove
                    </Button>
                  </li>
                );
              })}
            </ol>
          ) : (
            <p className="mt-4 text-sm text-muted">No steps yet.</p>
          )}
        </section>

        <section aria-labelledby="thumb-title" className="border-t border-line pt-4">
          <h2 id="thumb-title" className="font-semibold">
            Thumbnail
          </h2>
          <label className="mt-2 flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={thumbnail}
              onChange={(e) => {
                setThumbnail(e.target.checked);
                reset();
              }}
            />
            Also make a thumbnail
          </label>
          {thumbnail && (
            <div className="mt-3">
              <Input
                label="Fit inside a square of (px)"
                inputMode="numeric"
                value={thumbSide}
                onChange={(e) => {
                  setThumbSide(e.target.value);
                  reset();
                }}
                error={thumbBox === null ? "1 to 8192" : null}
              />
            </div>
          )}
        </section>

        <div className="flex flex-wrap gap-2 border-t border-line pt-4">
          <Button
            busy={transform.isPending}
            disabled={nothingToDo || (thumbnail && thumbBox === null)}
            onClick={apply}
          >
            Apply
          </Button>
          <Button
            variant="ghost"
            disabled={steps.length === 0}
            onClick={() => {
              edit([]);
            }}
          >
            Clear steps
          </Button>
        </div>
        {transform.isError && <ErrorAlert error={transform.error} title="Transform failed" />}
      </Card>
    </div>
  );
}
