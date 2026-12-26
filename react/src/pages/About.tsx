import PixelRippleGrid from "../components/ui/PixelRippleGrid";
import InfoPageLayout from "../components/InfoPageLayout";

export default function About() {
  return (
    <InfoPageLayout title="About SportsModelHub">
      <div className="smhui5-ripple-host" aria-hidden="true">
        <PixelRippleGrid backgroundColor="#0b1423" dotColor="#55799b55" hoverColor="#72a4cd" rippleColor="#6099c5" sparkColor="#b3d5f0" glowCoreColor="#628db5" glowMidColor="#3b6489" glowWashColor="#254461" glowStrength={0.23} columns={52} minCell={14} maxCell={24} revealDuration={0.7} rippleInterval={5} rippleStrength={0.65} />
      </div>
      <section><h2>What this site provides</h2><p>SportsModelHub brings together sports schedules, game data, betting-model analysis, and historical results in one place.</p></section>
      <section><h2>How to use the data</h2><p>Explore the dashboards by league, review model results and historical performance, and verify game information against official sources before making decisions.</p></section>
      <section><h2>Limits of model output</h2><p>Model estimates are not guarantees. Games, odds, injuries, data sources, and model assumptions can change.</p></section>
      <p><a href="/contact.html">Contact / Support</a></p>
    </InfoPageLayout>
  );
}
