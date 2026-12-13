import { CaretRightIcon, CheckCircleIcon, FilePlusIcon, PlayIcon, SparkleIcon, WarningCircleIcon } from "@phosphor-icons/react";
import { useState } from "react";
import type { DueCard, SyncResponse } from "@/api";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Skeleton } from "@/components/ui/skeleton";
import { FilterButton } from "@/components/FilterButton";
import { todayKst } from "@/lib/format";
import { cn } from "@/lib/utils";

type Props = {
  cards: DueCard[] | null;
  newCards: DueCard[] | null; // 한 번도 학습하지 않은 카드. 복습 목록과 따로 시작한다 (D72)
  topic: string | null; // 고른 카테고리. null이면 전체, ""는 카테고리 없는 개념
  onTopic: (topic: string | null) => void;
  error: string | null;
  syncIssues: SyncResponse | null;
  onStart: (pool: DueCard[], first?: DueCard) => void; // pool을 first부터 차례로 학습한다
  onUpload: () => void;
};

export function ReviewList({ cards, newCards, topic, onTopic, error, syncIssues, onStart, onUpload }: Props) {
  const topics = countTopics(cards ?? []);
  // 고른 주제의 카드를 다 복습해 목록에서 사라졌으면 전체를 보여 준다
  const active = topic !== null && topics.some((t) => t.key === topic) ? topic : null;
  const visible = (cards ?? []).filter((c) => active === null || (c.category ?? "") === active);
  const groups = groupByConcept(visible);
  const activeLabel = topics.find((t) => t.key === active)?.label;
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm text-muted-foreground">{todayKst()}</p>
          <h1 className="text-2xl font-semibold tracking-tight">오늘의 복습</h1>
          {visible.length > 0 && (
            <p className="mt-1 text-sm text-muted-foreground">
              {activeLabel && `${activeLabel} · `}카드 {visible.length}장 · 개념 {groups.length}개
            </p>
          )}
        </div>
        {visible.length > 0 && (
          <Button size="lg" onClick={() => onStart(visible)}>
            <PlayIcon weight="fill" aria-hidden /> {activeLabel ? `${activeLabel} 학습 시작` : "학습 시작"}
          </Button>
        )}
      </div>

      {topics.length > 1 && (
        <div role="group" aria-label="주제" className="flex flex-wrap gap-1.5">
          <FilterButton label="전체" count={cards?.length ?? 0} pressed={active === null} onClick={() => onTopic(null)} />
          {topics.map((t) => (
            <FilterButton key={t.key} label={t.label} count={t.count} pressed={active === t.key} onClick={() => onTopic(t.key)} />
          ))}
        </div>
      )}

      {syncIssues && <SyncIssues result={syncIssues} />}
      {newCards && newCards.length > 0 && <NewCards cards={newCards} onStart={onStart} />}
      {error && (
        <Alert variant="destructive">
          <WarningCircleIcon aria-hidden />
          <AlertTitle>복습할 카드를 불러오지 못했습니다</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {cards === null ? (
        !error && <ListSkeleton />
      ) : cards.length === 0 ? (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 py-10 text-center">
            <CheckCircleIcon weight="duotone" className="size-10 text-primary" aria-hidden />
            <div>
              <p className="font-medium">지금 복습할 카드가 없습니다</p>
              <p className="mt-1 text-sm text-muted-foreground">
                {newCards && newCards.length > 0
                  ? "한 번 학습한 카드는 다음 복습할 날이 되면 여기에 나옵니다."
                  : "새 개념 파일을 추가하거나, 개념 폴더의 파일을 고쳤다면 동기화하세요."}
              </p>
            </div>
            {!(newCards && newCards.length > 0) && (
              <Button variant="outline" onClick={onUpload}>
                <FilePlusIcon aria-hidden /> 개념 추가
              </Button>
            )}
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-3">
          {groups.map(({ conceptId, title, cards: group }) => (
            <Card key={conceptId} className="gap-0 py-0">
              <div className="flex items-center gap-2 border-b px-4 py-2">
                <Badge variant="secondary" className="font-mono">{conceptId}</Badge>
                <h2 className="font-medium">{title}</h2>
                <span className="ml-auto text-xs text-muted-foreground">{group.length}장</span>
                <Button variant="ghost" size="sm" onClick={() => onStart(group)} aria-label={`이 개념만 학습 (${title})`}>
                  <PlayIcon aria-hidden /> 이 개념만
                </Button>
              </div>
              <ul className="divide-y">
                {group.map((card) => (
                  <li key={card.card_id}>
                    <button
                      onClick={() => onStart(visible, card)}
                      className="flex w-full items-center gap-3 px-4 py-3 text-left text-[0.95rem] leading-relaxed transition-colors outline-none hover:bg-muted/60 focus-visible:bg-muted/60 focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset"
                    >
                      <span className="flex-1">{card.question}</span>
                      <CaretRightIcon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                    </button>
                  </li>
                ))}
              </ul>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}

// 새 카드: 원할 때 따로 시작한다. 한 번 평가하면 다음부터 복습 목록에 나온다.
// "개념 골라 학습"으로 원하는 개념의 새 카드만 시작할 수도 있다
function NewCards({ cards, onStart }: { cards: DueCard[]; onStart: (pool: DueCard[]) => void }) {
  const groups = groupByConcept(cards);
  const [picking, setPicking] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const chosen = cards.filter((c) => picked.has(c.concept_id));

  function toggle(conceptId: string, on: boolean) {
    const next = new Set(picked);
    if (on) next.add(conceptId);
    else next.delete(conceptId);
    setPicked(next);
  }

  return (
    <Card role="region" className="gap-0 py-0" aria-label="새 카드">
      <div className="flex flex-wrap items-center gap-3 px-4 py-3">
        <SparkleIcon weight="duotone" className="size-6 shrink-0 text-primary" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="font-medium">새 카드 {cards.length}장 · 개념 {groups.length}개</p>
          <p className="text-sm text-muted-foreground">아직 한 번도 학습하지 않은 카드입니다. 복습할 카드에는 넣지 않습니다.</p>
        </div>
        <Button variant="ghost" onClick={() => setPicking(!picking)} aria-expanded={picking}>
          <CaretRightIcon className={cn("transition-transform", picking && "rotate-90")} aria-hidden /> 개념 골라 학습
        </Button>
        <Button variant="outline" onClick={() => onStart(cards)}>
          <PlayIcon aria-hidden /> 새 카드 학습
        </Button>
      </div>
      {picking && (
        <div className="border-t px-4 py-3">
          <ul aria-label="새 카드가 있는 개념" className="max-h-80 space-y-0.5 overflow-y-auto">
            {groups.map((g) => (
              <li key={g.conceptId}>
                <label className="flex cursor-pointer items-center gap-3 rounded-md px-2 py-1.5 hover:bg-muted/60">
                  <Checkbox checked={picked.has(g.conceptId)} onCheckedChange={(v) => toggle(g.conceptId, v === true)}
                    aria-label={`${g.title} (${g.conceptId})`} />
                  <Badge variant="secondary" className="font-mono">{g.conceptId}</Badge>
                  <span className="min-w-0 flex-1 truncate">{g.title}</span>
                  {g.cards[0].category && <span className="hidden text-sm text-muted-foreground sm:inline">{g.cards[0].category}</span>}
                  <span className="text-sm text-muted-foreground tabular-nums">{g.cards.length}장</span>
                </label>
              </li>
            ))}
          </ul>
          <div className="mt-3 flex flex-wrap items-center justify-end gap-2">
            {picked.size > 0 && (
              <Button variant="ghost" size="sm" onClick={() => setPicked(new Set())}>선택 해제</Button>
            )}
            <Button onClick={() => onStart(chosen)} disabled={chosen.length === 0}>
              <PlayIcon weight="fill" aria-hidden />
              {chosen.length === 0 ? "개념을 고르세요" : `고른 개념 ${picked.size}개 학습 (${chosen.length}장)`}
            </Button>
          </div>
        </div>
      )}
    </Card>
  );
}

// 카테고리별 카드 수. 많은 순
function countTopics(cards: DueCard[]) {
  const counts = new Map<string, number>();
  for (const card of cards) counts.set(card.category ?? "", (counts.get(card.category ?? "") ?? 0) + 1);
  return [...counts]
    .map(([key, count]) => ({ key, label: key || "분류 없음", count }))
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label, "ko"));
}

function groupByConcept(cards: DueCard[]) {
  const groups = new Map<string, { conceptId: string; title: string; cards: DueCard[] }>();
  for (const card of cards) {
    const group = groups.get(card.concept_id) ?? { conceptId: card.concept_id, title: card.concept_title, cards: [] };
    group.cards.push(card);
    groups.set(card.concept_id, group);
  }
  return [...groups.values()];
}

function SyncIssues({ result }: { result: SyncResponse }) {
  return (
    <Alert variant={result.errors.length > 0 ? "destructive" : "default"}>
      <WarningCircleIcon aria-hidden />
      <AlertTitle>
        {result.errors.length > 0 ? `동기화하지 못한 항목 ${result.errors.length}개` : "동기화하며 확인할 내용"}
      </AlertTitle>
      <AlertDescription>
        <ul className="mt-1 list-disc space-y-0.5 pl-4">
          {result.errors.map((e, i) => (
            <li key={i}>
              <span className="font-mono">{e.source_ref}</span>: {e.message}
            </li>
          ))}
          {result.warnings.map((w, i) => (
            <li key={`warn-${i}`} className="text-warning">
              <span className="font-mono">{w.source_ref}</span>: {w.message}
            </li>
          ))}
          {result.dangling_refs.map((r, i) => (
            <li key={`ref-${i}`}>
              <span className="font-mono">{r.concept_id}</span> → <span className="font-mono">{r.ref}</span> (없는 개념)
            </li>
          ))}
        </ul>
      </AlertDescription>
    </Alert>
  );
}

function ListSkeleton() {
  return (
    <div className="space-y-3" aria-label="불러오는 중">
      {Array.from({ length: 2 }, (_, i) => (
        <Skeleton key={i} className="h-36 rounded-xl" />
      ))}
    </div>
  );
}
