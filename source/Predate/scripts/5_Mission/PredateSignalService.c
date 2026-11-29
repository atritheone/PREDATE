// Authoritative event producer. Receivers and the hunter only consume samples.
class PredateMapPulseCache
{
    ref array<PredateObservation> m_Current = {};
    ref array<PredateObservation> m_Previous = {};
    ref array<PredateObservation> m_Sorted = {};

    void Collect(PredateSignalTrack track, float now, bool hideSelected)
    {
        if (!track || (hideSelected && track.Selected)) return;
        PredateObservation sample = track.PlayerDisplaySample();
        if (sample && !sample.Expired(now)) m_Current.Insert(sample);
    }

    void SortIfChanged()
    {
        bool changed = m_Previous.Count() != m_Current.Count();
        for (int index = 0; !changed && index < m_Current.Count(); index++)
            changed = m_Previous[index] != m_Current[index];
        if (!changed) return;

        m_Sorted.Clear();
        m_Previous.Clear();
        foreach (PredateObservation sample : m_Current)
        {
            m_Previous.Insert(sample);
            PredateSignalService.InsertMapPulse(m_Sorted, sample);
        }
    }
}

class PredateSignalService
{
    static PredateSignalTrack Track(string owner, string subject)
    {
        PredateSignalTrack track = new PredateSignalTrack;
        track.OwnerId = owner;
        track.SubjectId = subject;
        return track;
    }

    static bool Load(PredateSession s)
    {
        PredateWorldState state = s.m_WorldState;
        float now = state.SimulationSeconds;
        if (state.SignalSchema == 0)
        {
            // Native JSON constructs default child objects for missing reference fields.
            bool hasLegacyData;
            if (state.PlayerSignal && (state.PlayerSignal.OwnerId != "" || state.PlayerSignal.EverLocked || state.PlayerSignal.History.Count() > 0)) hasLegacyData = true;
            if (state.BotSignal && (state.BotSignal.OwnerId != "" || state.BotSignal.EverLocked || state.BotSignal.History.Count() > 0)) hasLegacyData = true;
            if (state.PlayerActivity && state.PlayerActivity.Energy != 0) hasLegacyData = true;
            if (state.BotActivity && state.BotActivity.Energy != 0) hasLegacyData = true;
            if (hasLegacyData)
                return PredatePersistence.Fail(s, "Signal data has no schema");
            state.PlayerSignal = Track("player-01", s.m_HuntProgress.Operator.Id);
            state.PlayerActivity = new PredateSignatureActivity;
            state.BotActivity = new PredateSignatureActivity;
            // Retain the legacy cooldown, but never fabricate an old sample origin.
            state.PlayerSignal.Selected = s.m_HuntProgress.Selected;
            state.PlayerSignal.EverLocked = s.m_HuntProgress.Selected || s.m_HuntProgress.HasPulse || s.m_HuntProgress.PulseRemaining > 0;
            state.PlayerSignal.NextPulseAt = now + s.m_HuntProgress.PulseRemaining;
            s.m_HuntProgress.HasPulseOrigin = false;
            state.SignalSchema = 1;
        }
        if (state.SignalSchema != 1 || !state.PlayerSignal || !state.PlayerActivity || !state.BotActivity)
            return PredatePersistence.Fail(s, "Unsupported signal state");
        if (state.PlayerSignal.OwnerId != "player-01" || state.PlayerSignal.SubjectId != s.m_HuntProgress.Operator.Id)
            return PredatePersistence.Fail(s, "Invalid signal ownership");
        state.PlayerSignal.NormalizeLoaded();
        state.BotSignal = null;
        if (!state.PlayerSignal.Validate(now)) return PredatePersistence.Fail(s, "Invalid signal schedule/history");
        if (!state.HuntReceiver) state.HuntReceiver = new PredateHuntReceiver;
        if (!state.HuntReceiver.Valid(now, s.m_HuntProgress.Operator.Id)) return PredatePersistence.Fail(s, "Invalid private hunt receiver");
        state.PlayerSignal.UseBearingSectors(now);
        if (!state.PulseBroadcast) state.PulseBroadcast = new PredatePulseBroadcast;
        if (state.PulseBroadcast.NextAt == -1) state.PulseBroadcast.NextAt = state.PlayerSignal.NextPulseAt;
        if (!state.PulseBroadcast.Valid(now)) return PredatePersistence.Fail(s, "Invalid pulse broadcast");
        state.PlayerSignal.NextPulseAt = state.PulseBroadcast.NextAt;
        SyncReceiverProgress(s);
        if (!ValidEnergy(state.PlayerActivity.Energy) || !ValidEnergy(state.BotActivity.Energy)) return PredatePersistence.Fail(s, "Invalid signature activity");
        if (!PredateInformationMath.Finite(state.PlayerInterceptionUntil) || !PredateInformationMath.Finite(state.BotInterceptionUntil) || state.PlayerInterceptionUntil < 0 || state.BotInterceptionUntil < 0)
            return PredatePersistence.Fail(s, "Invalid interception warning");
        return true;
    }

    static bool ValidEnergy(float energy)
    {
        return PredateInformationMath.Finite(energy) && energy >= 0 && energy <= 1;
    }

    static void CaptureActor(PlayerBase actor, PredateSignatureActivity activity)
    {
        if (!actor || !activity) return;
        int count = actor.m_PredatePendingShots;
        actor.m_PredatePendingShots = 0;
        activity.RecordShots(count);
        int blasts = actor.m_PredatePendingExplosions;
        actor.m_PredatePendingExplosions = 0;
        activity.RecordExplosions(blasts);
    }

    static bool OperatingEngine(PlayerBase actor)
    {
        if (!actor) return false;
        HumanCommandVehicle command = actor.GetCommand_Vehicle();
        if (!command) return false;
        Transport transport = command.GetTransport();
        // Seat animation types are not crew indexes. Attribute the engine to
        // the actual driver, never another occupant using the same animation.
        if (!transport || transport.CrewMemberIndex(actor) != 0) return false;
        ExpansionVehicle vehicle;
        if (!ExpansionVehicle.Get(vehicle, transport)) return false;
        return vehicle.EngineIsOn();
    }

    static void Capture(PredateSession s)
    {
        if (!s.m_HuntConfig.EnableSharedSignals || !s.m_WorldState) return;
        CaptureActor(s.m_HuntBot, s.m_WorldState.BotActivity);
        array<Man> players = new array<Man>;
        GetGame().GetPlayers(players);
        foreach (Man man : players)
        {
            PlayerBase player = PlayerBase.Cast(man);
            if (player && player.GetIdentity()) CaptureActor(player, s.m_WorldState.PlayerActivity);
        }
    }

    static void Select(PredateSession s, bool selected)
    {
        s.m_HuntProgress.Selected = selected;
        s.m_WorldState.PlayerSignal.SetPlayerTracking(selected);
        SyncReceiverProgress(s);
    }

    static void ClearDefeatedSignal(PredateSignalTrack track)
    {
        track.SetPlayerTracking(false);
        track.LastSample = null;
        track.History.Clear();
        track.Reception = PredatePulseReception.UNAVAILABLE;
    }

    static bool DropOutOfRangeTrack(PredateSignalTrack track)
    {
        if (!track || !track.Selected || track.Reception != PredatePulseReception.OUT_OF_RANGE) return false;
        track.SetPlayerTracking(false);
        track.LastSample = null;
        return true;
    }

    static bool RetireDefeatedSignal(PredateSession session, int slot, bool trackedOnly, bool playerKill = false)
    {
        string id = PredateProtocol.OperatorAt(slot);
        if (id == "") return false;
        PredateSignalTrack track = session.m_WorldState.PlayerSignal;
        PredatePeerBinding peer;
        if (id != session.m_HuntProgress.Operator.Id)
        {
            if (session.m_PeerRoster) peer = session.m_PeerRoster.Find(id);
            if (!peer) return false;
            track = peer.State.PlayerReceiver;
        }
        if (!track || (trackedOnly && !track.Selected)) return false;

        if (track.Selected && !playerKill && session.m_Score)
        {
            PredateOperatorRecord target = session.m_HuntProgress.Operator;
            if (peer) target = peer.State.Operator;
            session.m_Score.RecordPursuitOutcome(target, "Signal lost");
        }
        ClearDefeatedSignal(track);
        if (peer) peer.State.InterceptedUntil = 0;
        else
        {
            session.m_WorldState.BotInterceptionUntil = 0;
            SyncReceiverProgress(session);
        }
        return true;
    }

    static void ConfirmPlayerKills(PredateSession session, array<int> kills)
    {
        foreach (int slot : kills) RetireDefeatedSignal(session, slot, false, true);
    }

    static void WriteHistory(PredateSession s, ScriptRPC rpc, bool visible, PredateSignalTrack track)
    {
        if (!visible || !track)
        {
            int emptyCount;
            rpc.Write(emptyCount);
            return;
        }
        int count = Math.Min(track.History.Count(), PredateProtocol.MAX_BEARING_HISTORY);
        rpc.Write(count);
        for (int index = 0; index < count; index++)
        {
            PredateObservation sample = track.History[track.History.Count() - 1 - index];
            int bearing = Math.Round(sample.Bearing);
            bearing = bearing % 360;
            rpc.Write(bearing);
            rpc.Write(sample.BearingError);
            float age = Math.Max(0, s.m_WorldState.SimulationSeconds - sample.ObservedAt);
            rpc.Write(age);
            rpc.Write(sample.Origin);
            int distanceBand = Math.Ceil(sample.PulseDistance / PredateBearingPulse.BAND_METRES);
            rpc.Write(distanceBand);
        }
    }

    static bool SamplePlayerPulse(PredateSignalTrack track, PlayerBase player, PlayerBase actor, float now, PredateConfig config)
    {
        if (!track) return false;
        track.UseBearingSectors(now);
        if (now < track.NextPulseAt) return false;
        vector position;
        bool transmitting = actor && actor.IsAlive();
        if (transmitting) position = actor.GetPosition();
        RecordPlayerPulse(track, player.GetPosition(), position, transmitting, now, now + PredateBearingPulse.INTERVAL, config);
        return true;
    }

    static void RecordPlayerPulse(PredateSignalTrack track, vector origin, vector position, bool transmitting, float at, float next, PredateConfig config)
    {
        track.BroadcastTime = at;
        track.NextPulseAt = next;
        track.Reception = PredateSignalRules.Reception(origin, position, transmitting);
        PredateObservation reading;
        if (track.Reception == PredatePulseReception.BEARING)
            reading = PredateSignalRules.ReceiverReading(track, origin, position, at, config);
        track.RecordSample(reading);
    }

    static bool ListenPlayer(PredateSignalTrack track, PlayerBase player, PlayerBase actor, int deployment, PredatePulseBroadcast broadcast, PredateConfig config)
    {
        float at = broadcast.At;
        track.UseBearingSectors(Math.Max(0, at));
        track.NextPulseAt = broadcast.NextAt;
        if (at < 0) return false;
        vector position;
        bool transmitting = actor && actor.IsAlive() && broadcast.Find(track.SubjectId, deployment, position);
        RecordPlayerPulse(track, player.GetPosition(), position, transmitting, at, broadcast.NextAt, config);
        return true;
    }

    static bool Transmit(PredateSession s, PlayerBase player, float now)
    {
        PredateWorldState state = s.m_WorldState;
        PredatePulseBroadcast broadcast = state.PulseBroadcast;
        if (!broadcast.Begin(now)) return false;
        broadcast.Add("player-01", state.PlayerLife, player.GetPosition());
        if (s.m_HuntBot && s.m_HuntBot.IsAlive())
            broadcast.Add(s.m_HuntProgress.Operator.Id, s.m_HuntProgress.Operator.Deployment, s.m_HuntBot.GetPosition());
        if (s.m_PeerRoster)
        {
            foreach (PredatePeerBinding peer : s.m_PeerRoster.m_Bindings)
                if (peer.Actor && peer.Actor.IsAlive())
                    broadcast.Add(peer.State.Operator.Id, peer.State.Operator.Deployment, peer.Actor.GetPosition());
        }
        return true;
    }

    static void AddMapPulse(array<PredateObservation> samples, PredateSignalTrack track, float now, bool hideSelected)
    {
        if (!track || (hideSelected && track.Selected)) return;
        PredateObservation sample = track.PlayerDisplaySample();
        if (!sample || sample.Expired(now)) return;
        InsertMapPulse(samples, sample);
    }

    static void InsertMapPulse(array<PredateObservation> samples, PredateObservation sample)
    {
        // Sort on the server so the overlay can stack even rivals in the same distance band.
        int position;
        while (position < samples.Count() && samples[position].PulseDistance >= sample.PulseDistance)
            position++;
        samples.InsertAt(sample, position);
    }

    static void WriteMapPulses(PredateSession s, ScriptRPC rpc, bool visible, bool hideSelected)
    {
        int count;
        if (!visible || !s.m_WorldState)
        {
            rpc.Write(count);
            return;
        }
        PredateMapPulseCache cache = s.m_MapPulseCache;
        cache.m_Current.Clear();
        float now = s.m_WorldState.SimulationSeconds;
        cache.Collect(s.m_WorldState.PlayerSignal, now, hideSelected);
        if (s.m_PeerRoster)
        {
            foreach (PredatePeerBinding binding : s.m_PeerRoster.m_Bindings)
                cache.Collect(binding.State.PlayerReceiver, now, hideSelected);
        }
        cache.SortIfChanged();
        count = cache.m_Sorted.Count();
        rpc.Write(count);
        foreach (PredateObservation sample : cache.m_Sorted)
        {
            rpc.Write(sample.SubjectId);
            int sector = sample.Bearing;
            rpc.Write(sector);
            int distanceBand = Math.Ceil(sample.PulseDistance / PredateBearingPulse.BAND_METRES);
            rpc.Write(distanceBand);
        }
    }

    static void MarkPlayerHunted(PredateSession s, float now)
    {
        // Renew a single hunt episode across successive interception pulses.
        float until = now + PredateBearingPulse.INTERVAL + 30;
        s.m_WorldState.PlayerInterceptionUntil = Math.Max(s.m_WorldState.PlayerInterceptionUntil, until);
    }

    static void SyncReceiverProgress(PredateSession s)
    {
        PredateSignalTrack track = s.m_WorldState.PlayerSignal;
        float now = s.m_WorldState.SimulationSeconds;
        s.m_HuntProgress.Selected = track.Selected;
        s.m_HuntProgress.PulseRemaining = Math.Max(0, track.NextPulseAt - now);
        s.m_HuntProgress.HasPulse = false;
        s.m_HuntProgress.HasPulseOrigin = false;
        if (track.LastSample)
        {
            s.m_HuntProgress.HasPulse = !track.LastSample.Expired(now);
            s.m_HuntProgress.HasPulseOrigin = true;
            s.m_HuntProgress.PulseOrigin = track.LastSample.Origin;
            s.m_HuntProgress.LastBearing = track.LastSample.Bearing;
            s.m_HuntProgress.LastBearingError = track.LastSample.BearingError;
            s.m_HuntProgress.PulseAge = Math.Max(0, now - track.LastSample.ObservedAt);
        }
    }

    static bool Tick(PredateSession s, PlayerBase player, float seconds)
    {
        PredateWorldState state = s.m_WorldState;
        float now = state.SimulationSeconds;
        PredateSignalTrack track = state.PlayerSignal;
        bool transmitted = Transmit(s, player, now);
        if (transmitted)
        {
            ListenPlayer(track, player, s.m_HuntBot, s.m_HuntProgress.Operator.Deployment, state.PulseBroadcast, s.m_HuntConfig);
            if (track.Selected && track.LastSample)
            {
                state.BotInterceptionUntil = now + PredateBearingPulse.INTERVAL + 30;
                if (s.m_Score) s.m_Score.RecordPulse(player, s.m_HuntBot, track.LastSample);
            }
            if (s.m_PeerRoster) s.m_PeerRoster.SampleForPlayer(s, player, true);
        }
        SyncReceiverProgress(s);
        if (!s.m_HuntConfig.EnableSharedSignals) return transmitted;
        player.m_PredateSignatureRegistered = true;
        Capture(s);
        if (OperatingEngine(player)) state.PlayerActivity.RecordEngineUse(seconds);
        if (OperatingEngine(s.m_HuntBot)) state.BotActivity.RecordEngineUse(seconds);
        state.PlayerActivity.Advance(seconds);
        state.BotActivity.Advance(seconds);
        return transmitted;
    }

    static void NewDeployment(PredateSession s, bool preserveReceiver = false)
    {
        s.m_WorldState.Hunter = new PredateHunterState;
        s.m_WorldState.Hunter.OwnerId = s.m_HuntProgress.Operator.Id;
        if (!preserveReceiver)
        {
            // Development range reset also resets the shared transmission phase.
            s.m_WorldState.PlayerSignal = Track("player-01", s.m_HuntProgress.Operator.Id);
            s.m_WorldState.PulseBroadcast = new PredatePulseBroadcast;
            s.m_WorldState.PulseBroadcast.NextAt = s.m_WorldState.SimulationSeconds;
        }
        s.m_WorldState.HuntReceiver = new PredateHuntReceiver;
        s.m_WorldState.BotActivity = new PredateSignatureActivity;
        if (!preserveReceiver) s.m_WorldState.PlayerInterceptionUntil = 0;
        s.m_WorldState.BotInterceptionUntil = 0;
        s.m_HuntProgress.HasPulseOrigin = false;
    }

    static void ResetPlayerTrackForDeployment(PredateSignalTrack track, float nextPulse)
    {
        track.SetPlayerTracking(false);
        track.EverLocked = false;
        track.LastSample = null;
        track.History.Clear();
        track.Reception = PredatePulseReception.WAITING;
        track.NextPulseAt = nextPulse;
    }

    static void PlayerRedeployed(PredateSession s, PlayerBase player)
    {
        PredateWorldState state = s.m_WorldState;
        PredatePulseBroadcast broadcast = state.PulseBroadcast;
        ResetPlayerTrackForDeployment(state.PlayerSignal, broadcast.NextAt);
        ListenPlayer(state.PlayerSignal, player, s.m_HuntBot, s.m_HuntProgress.Operator.Deployment, broadcast, s.m_HuntConfig);
        if (s.m_PeerRoster)
        {
            s.m_PeerRoster.ResetPlayerDeploymentTracks(broadcast.NextAt);
            s.m_PeerRoster.SampleForPlayer(s, player, false);
        }
        state.PlayerActivity = new PredateSignatureActivity;
        state.PlayerInterceptionUntil = 0;
        state.BotInterceptionUntil = 0;
        s.m_HuntProgress.PulseAge = 0;
        s.m_HuntProgress.MapRadius = 0;
        SyncReceiverProgress(s);
    }

}
