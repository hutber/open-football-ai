import { useRouter } from "next/router";
import { Folder } from "../components/Folder";
export default function ClubFolder() {
  const { isReady, query } = useRouter();
  const path = String(query.path || "");
  return isReady ? <Folder key={path} path={path} /> : null;
}
