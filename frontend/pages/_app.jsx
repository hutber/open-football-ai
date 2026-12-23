import "../styles/touchline.css";
import "../styles/library.css";
import "../styles/processing.css";
import { Symbols } from "../components/Icons";

export default function Touchline({ Component, pageProps }) {
  return (
    <>
      <Symbols />
      <Component {...pageProps} />
    </>
  );
}
