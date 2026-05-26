import { NewProjectWizard } from "./new-project-wizard";

export default async function NewProjectPage({ params }: { params: Promise<{ orgSlug: string }> }) {
  const { orgSlug } = await params;

  return <NewProjectWizard orgSlug={orgSlug} />;
}
