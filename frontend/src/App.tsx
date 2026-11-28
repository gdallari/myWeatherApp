import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

export function App() {
  return (
    <main className="mx-auto flex min-h-svh max-w-3xl flex-col gap-6 p-6">
      <Card>
        <CardHeader>
          <CardTitle>
            <h1 className="text-2xl font-semibold">App</h1>
          </CardTitle>
          <CardDescription>
            Scheletro pronto per la software factory.
          </CardDescription>
        </CardHeader>
        <CardContent className="text-muted-foreground text-sm">
          Interfaccia costruita con i componenti shadcn/ui in src/components/ui.
        </CardContent>
      </Card>
    </main>
  );
}
