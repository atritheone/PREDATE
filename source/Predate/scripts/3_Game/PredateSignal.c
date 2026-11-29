// Shared schedule and sampling rules for human and AI receivers.
class PredateSignatureActivity
{
    float Energy;

    void RecordShots(int count)
    {
        Energy = Math.Clamp(Energy + Math.Clamp(count, 0, 32) * 0.25, 0, 1);
    }

    void RecordExplosions(int count)
    {
        Energy = Math.Clamp(Energy + Math.Clamp(count, 0, 8) * 0.5, 0, 1);
    }

    void RecordEngineUse(float seconds)
    {
        if (!PredateInformationMath.Finite(seconds) || seconds <= 0) return;
        Energy = Math.Clamp(Energy + Math.Min(seconds, 5) * 0.02, 0, 1);
    }

    void Advance(float seconds)
    {
        Energy = Math.Clamp(Energy - Math.Max(0, seconds) * 0.005, 0, 1);
    }
}

enum PredatePulseReception
{
    WAITING,
    BEARING,
    CLOSE,
    OUT_OF_RANGE,
    UNAVAILABLE
}

class PredatePulseTransmission
{
    string OperatorId;
    int Deployment;
    vector Origin;
}

// Server-only snapshot of the last shared radio interval.
class PredatePulseBroadcast
{
    float At = -1;
    float NextAt = -1;
    ref array<ref PredatePulseTransmission> Transmissions = {};
    [NonSerialized()]
    protected ref map<string, PredatePulseTransmission> m_Index;

    bool Begin(float now)
    {
        if (now < NextAt) return false;
        NextAt += (Math.Floor((now - NextAt) / PredateBearingPulse.INTERVAL) + 1) * PredateBearingPulse.INTERVAL;
        At = now;
        Transmissions.Clear();
        if (m_Index) m_Index.Clear();
        return true;
    }

    void Add(string id, int deployment, vector origin)
    {
        PredatePulseTransmission transmission = new PredatePulseTransmission;
        transmission.OperatorId = id;
        transmission.Deployment = deployment;
        transmission.Origin = origin;
        Transmissions.Insert(transmission);
        if (m_Index) m_Index.Insert(id, transmission);
    }

    bool Find(string id, int deployment, out vector origin)
    {
        if (!m_Index)
        {
            m_Index = new map<string, PredatePulseTransmission>;
            foreach (PredatePulseTransmission transmission : Transmissions)
                m_Index.Insert(transmission.OperatorId, transmission);
        }
        PredatePulseTransmission match = m_Index.Get(id);
        if (!match || match.Deployment != deployment) return false;
        origin = match.Origin;
        return true;
    }

    bool Valid(float now)
    {
        if (!Transmissions || Transmissions.Count() > PredateProtocol.MAX_OPERATORS + 1) return false;
        if (!PredateInformationMath.Finite(NextAt) || NextAt < 0 || !PredateInformationMath.Finite(At)) return false;
        if (At == -1) return Transmissions.Count() == 0;
        if (At < 0 || At > now || NextAt <= At || NextAt > At + PredateBearingPulse.INTERVAL + 0.01) return false;
        array<string> seen = {};
        foreach (PredatePulseTransmission item : Transmissions)
        {
            if (!item || item.Deployment < 1 || !PredateInformationMath.FiniteVector(item.Origin)) return false;
            if (item.OperatorId != "player-01" && PredateProtocol.OperatorSlot(item.OperatorId) < 0) return false;
            if (seen.Find(item.OperatorId) >= 0) return false;
            seen.Insert(item.OperatorId);
        }
        return true;
    }
}

class PredateSignalTrack
{
    string OwnerId;
    string SubjectId;
    bool Selected;
    bool EverLocked;
    float NextPulseAt;
    int NextSampleSerial = 1;
    vector BroadcastCenter;
    float BroadcastRadius;
    float BroadcastTime;
    int PlayerPulseFormat;
    int Reception;
    ref PredateObservation LastSample;
    ref array<ref PredateObservation> History = new array<ref PredateObservation>;

    void NormalizeLoaded()
    {
        if (History && History.Count() > 1 && History.Count() <= 4)
        {
            array<ref PredateObservation> chronological = new array<ref PredateObservation>;
            foreach (PredateObservation historical : History)
            {
                if (!historical) return; // Validation rejects malformed history.
                int position;
                while (position < chronological.Count() && chronological[position].ObservedAt <= historical.ObservedAt) position++;
                if (position == chronological.Count()) chronological.Insert(historical);
                else chronological.InsertAt(historical, position);
            }
            History = chronological;
        }
        // The engine writes a null script reference as {} and loads it as a
        // default object. Only that exact empty representation means absent.
        PredateObservation sample = LastSample;
        if (!sample) return;
        if (sample.MapCenter != vector.Zero || sample.MapRadius != 0 || sample.PulseDistance != 0 || sample.DistanceBand != 0 || sample.DistanceBandWidth != 0) return;
        if (sample.Serial == 0 && sample.EventKey == "" && sample.ObserverId == "" && sample.SubjectId == "" && sample.Source == 0 && sample.ObservedAt == 0 && sample.ExpiresAt == 0 && sample.Confidence == 0 && sample.Magnitude == 0 && !sample.HasPosition && !sample.HasBearing && sample.Estimate == vector.Zero && sample.Origin == vector.Zero && sample.Radius == 0 && sample.Bearing == 0 && sample.BearingError == 0)
            LastSample = null;
    }

    void SkipUnselected(float now, float interval)
    {
        if (interval <= 0 || !EverLocked || Selected || now < NextPulseAt) return;
        NextPulseAt += (Math.Floor((now - NextPulseAt) / interval) + 1) * interval;
    }

    void SetSelected(bool selected, float now, float interval)
    {
        if (selected && !EverLocked)
        {
            EverLocked = true;
            NextPulseAt = now;
        }
        else if (selected && !Selected) SkipUnselected(now, interval);
        Selected = selected;
    }

    bool Due(float now) { return Selected && EverLocked && now >= NextPulseAt; }

    void SetPlayerTracking(bool selected)
    {
        Selected = selected;
        if (selected) EverLocked = true;
    }

    bool HasLostPlayerReception()
    {
        return Reception == PredatePulseReception.OUT_OF_RANGE || Reception == PredatePulseReception.UNAVAILABLE;
    }

    void UseBearingSectors(float now)
    {
        if (PlayerPulseFormat == 2) return;
        if (PlayerPulseFormat == 1)
        {
            // Keep historical bearings and the schedule. Older saved pulses have no sampled distance.
            PlayerPulseFormat = 2;
            LastSample = null;
            return;
        }
        PlayerPulseFormat = 2;
        BroadcastCenter = vector.Zero;
        BroadcastRadius = 0;
        BroadcastTime = 0;
        NextPulseAt = now;
        LastSample = null;
        History.Clear();
    }

    bool Consume(float now, float interval, PredateObservation observation)
    {
        if (interval <= 0 || !Due(now)) return false;
        if (observation && (!observation.Valid(OwnerId, now) || observation.SubjectId != SubjectId || observation.Source != PredateObservationSource.SIGNAL || observation.ObservedAt != now)) return false;
        NextPulseAt += (Math.Floor((now - NextPulseAt) / interval) + 1) * interval;
        RecordSample(observation);
        return true;
    }

    PredateObservation PlayerDisplaySample()
    {
        if (PlayerPulseFormat != 2 || HasLostPlayerReception()) return null;
        if (LastSample) return LastSample;
        // A skipped close-range pulse leaves earlier readings in the receiver history.
        if (!Selected || Reception != PredatePulseReception.CLOSE || History.Count() == 0) return null;
        PredateObservation previous = History[History.Count() - 1];
        if (previous && previous.PulseDistance > 0) return previous;
        return null;
    }

    void RecordSample(PredateObservation observation)
    {
        NextSampleSerial++;
        LastSample = null;
        if (!observation) return; // Close approach consumes the scheduled slot.
        LastSample = observation.Copy();
        PredateObservation historical = observation.Copy();
        History.Insert(historical);
        while (History.Count() > 4) History.RemoveOrdered(0);
    }

    bool Validate(float now)
    {
        if (OwnerId == "" || SubjectId == "" || OwnerId == SubjectId || NextSampleSerial < 1) return false;
        if (!PredateInformationMath.Finite(NextPulseAt) || NextPulseAt < 0 || !History || History.Count() > 4) return false;
        if (Selected && !EverLocked) return false;
        if (PlayerPulseFormat < 0 || PlayerPulseFormat > 2) return false;
        if (Reception < PredatePulseReception.WAITING || Reception > PredatePulseReception.UNAVAILABLE) return false;
        if (PlayerPulseFormat > 0 && (OwnerId != "player-01" || BroadcastRadius != 0)) return false;
        if (PlayerPulseFormat == 2 && LastSample && LastSample.PulseDistance <= 0) return false;
        if (BroadcastRadius != 0)
        {
            if (OwnerId != "player-01" || !PredatePulseArea.Valid(BroadcastCenter, BroadcastRadius)) return false;
            if (!PredateInformationMath.Finite(BroadcastTime) || BroadcastTime < 0 || BroadcastTime > now) return false;
        }
        if (LastSample && (!LastSample.Valid(OwnerId, now) || LastSample.SubjectId != SubjectId || LastSample.Source != PredateObservationSource.SIGNAL)) return false;
        foreach (PredateObservation observation : History)
            if (!observation || !observation.Valid(OwnerId, now) || observation.SubjectId != SubjectId || observation.Source != PredateObservationSource.SIGNAL) return false;
        return true;
    }
}

class PredatePulseArea
{
    string OperatorId;
    vector Center;
    float Radius;
    float Age;

    static bool Valid(vector center, float radius)
    {
        return PredateInformationMath.FiniteVector(center) && center[1] == 0 && PredateInformationMath.Finite(radius) && radius > 0;
    }

    // All positions in a cell share one center. Repeated pulses in that cell
    // cannot be averaged into a finer fix. The circle covers the whole cell.
    static vector CoarseCenter(vector sample, float radius)
    {
        float side = radius * 1.25;
        return Vector((Math.Floor(sample[0] / side) + 0.5) * side, 0, (Math.Floor(sample[2] / side) + 0.5) * side);
    }
}

class PredateBearingPulse
{
    static const int DEGREES = 15;
    static const float INTERVAL = 90;
    static const float REACH = 5000;
    static const int BAND_METRES = 200;
    static const int MAX_BAND = 25;
    string OperatorId;
    int Start;
    int DistanceBand;

    static bool Valid(int start) { return start >= 0 && start < 360; }

    static bool Contains(int start, float bearing)
    {
        return PredateMath.WrapHeading(bearing - start) < DEGREES;
    }

    static bool Overlap(int first, int second)
    {
        return Contains(first, second) || Contains(second, first);
    }

    static int SampleStart(float heading, PredateObservation previous)
    {
        int whole = Math.Floor(heading);
        int excluded = DEGREES;
        if (previous)
        {
            int previousStart = previous.Bearing;
            excluded = (whole - previousStart + 360) % 360;
        }
        int count = DEGREES;
        if (excluded < DEGREES) count--;
        int offset = Math.RandomInt(0, count);
        if (excluded < DEGREES && offset >= excluded) offset++;
        return (whole - offset + 360) % 360;
    }

    int Color()
    {
        float fraction = (DistanceBand - 1) / (MAX_BAND - 1.0);
        return ARGB(255, 255, Math.Round(52 + 168 * fraction), Math.Round(42 + 30 * fraction));
    }

    string DistanceText(string separator = "–")
    {
        int start = (DistanceBand - 1) * BAND_METRES;
        int end = DistanceBand * BAND_METRES;
        return start.ToString() + separator + end.ToString() + " m";
    }

    static string RangeText(int start, string separator = "–")
    {
        return PredateMath.BearingDigits(start) + separator + PredateMath.BearingDigits((start + DEGREES) % 360) + "°";
    }
}

class PredateSignalRules
{
    static const float FINAL_APPROACH_METRES = 200;

    static bool FinalApproach(vector observer, vector subject)
    {
        vector delta = subject - observer;
        delta[1] = 0;
        return delta.LengthSq() <= FINAL_APPROACH_METRES * FINAL_APPROACH_METRES;
    }

    static int Reception(vector origin, vector subject, bool transmitting)
    {
        if (!transmitting) return PredatePulseReception.UNAVAILABLE;
        vector offset = subject - origin;
        offset[1] = 0;
        float distanceSquared = offset.LengthSq();
        if (distanceSquared <= FINAL_APPROACH_METRES * FINAL_APPROACH_METRES) return PredatePulseReception.CLOSE;
        if (distanceSquared > PredateBearingPulse.REACH * PredateBearingPulse.REACH) return PredatePulseReception.OUT_OF_RANGE;
        return PredatePulseReception.BEARING;
    }

    static bool WithinFinalApproach(vector observer, vector subject, float radius)
    {
        vector delta = subject - observer;
        delta[1] = 0;
        return delta.LengthSq() < radius * radius;
    }

    static PredateObservation ReceiverReading(PredateSignalTrack track, vector origin, vector targetTruth, float now, PredateConfig config)
    {
        if (!PredateInformationMath.FiniteVector(origin) || !PredateInformationMath.FiniteVector(targetTruth)) return null;
        if (FinalApproach(origin, targetTruth)) return null;
        vector difference = targetTruth - origin;
        difference[1] = 0;
        float distanceSquared = difference.LengthSq();
        if (distanceSquared > PredateBearingPulse.REACH * PredateBearingPulse.REACH) return null;
        PredateObservation observation = Reading(track, origin, targetTruth, now, PredateBearingPulse.INTERVAL, config, 0, 0, false);
        if (!observation) return null;
        observation.Bearing = PredateBearingPulse.SampleStart(PredateMath.CameraHeading(difference), track.LastSample);
        observation.BearingError = PredateBearingPulse.DEGREES / 2.0;
        float distance = Math.Min(PredateBearingPulse.REACH, Math.Sqrt(distanceSquared));
        if (track.OwnerId == "player-01") observation.PulseDistance = distance;
        else
        {
            observation.DistanceBand = Math.Ceil(distance / PredateBearingPulse.BAND_METRES);
            observation.DistanceBandWidth = PredateBearingPulse.BAND_METRES;
        }
        observation.MapCenter = vector.Zero;
        observation.MapRadius = 0;
        return observation;
    }

    // Each AI receiver takes its own bearing sample and retains its own history.
    static PredateObservation Sample(PredateSignalTrack track, vector origin, vector targetTruth, float now, PredateConfig config, float energy, float randomUnit)
    {
        if (!track || !track.Due(now)) return null;
        return Reading(track, origin, targetTruth, now, config.PulseInterval, config, energy, randomUnit);
    }

    static PredateObservation Reading(PredateSignalTrack track, vector origin, vector targetTruth, float now, float interval, PredateConfig config, float energy, float randomUnit, bool applyConfiguredCutoff = true)
    {
        if (!PredateInformationMath.FiniteVector(origin) || !PredateInformationMath.FiniteVector(targetTruth)) return null;
        if (applyConfiguredCutoff && WithinFinalApproach(origin, targetTruth, config.FinalApproachRadius)) return null;
        float strength = Math.Clamp(energy, 0, 1);
        float error = Math.Max(0, config.BearingErrorDegrees * (1 - 0.5 * strength));
        int center = PredateMath.Bearing(origin, targetTruth);
        int jitter = Math.Round(Math.Clamp(randomUnit, -1, 1) * error);
        int bearing = (center + jitter + 360) % 360;
        PredateObservation observation = new PredateObservation;
        observation.Serial = track.NextSampleSerial;
        observation.EventKey = "signal-" + track.OwnerId + "-" + track.SubjectId + "-" + track.NextSampleSerial;
        observation.ObserverId = track.OwnerId;
        observation.SubjectId = track.SubjectId;
        observation.Source = PredateObservationSource.SIGNAL;
        observation.ObservedAt = now;
        observation.ExpiresAt = now + interval * 2;
        observation.Confidence = 0.65 + 0.2 * strength;
        observation.HasBearing = true;
        observation.Origin = origin;
        observation.Bearing = bearing;
        // Include the half-degree rounding of the underlying true bearing.
        observation.BearingError = Math.Ceil(error) + 0.5;
        if (track.OwnerId == "player-01" && config.FinalApproachRadius > 0)
        {
            observation.MapRadius = config.FinalApproachRadius;
            observation.MapCenter = PredatePulseArea.CoarseCenter(targetTruth, observation.MapRadius);
        }
        return observation;
    }
}
