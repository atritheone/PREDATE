// Static terrain knowledge only. Dynamic actors, vehicles and inventory never
// affect route scores; selecting a route cannot reveal an unseen opponent.
class PredateRoutePlanner
{
    static bool IsLux()
    {
        string worldName = GetGame().GetWorldName();
        worldName.ToLower();
        return worldName == "lux";
    }

    static bool Snap(vector point, float radius, out vector sampled)
    {
        PGFilter filter = ExpansionPathFilters.GetInstance().m_PathFilter_NoClosedDoors_NoJumpClimb;
        return GetGame().GetWorld().GetAIWorld().SampleNavmeshPosition(point, radius, filter, sampled);
    }
    static bool Land(vector point)
    {
        float size = GetGame().GetWorld().GetWorldSize();
        if (point[0] <= 10 || point[2] <= 10 || point[0] >= size - 10 || point[2] >= size - 10) return false;
        return !GetGame().SurfaceIsSea(point[0], point[2]) && !GetGame().SurfaceIsPond(point[0], point[2]);
    }

    static float Cover(vector position)
    {
        array<Object> objects = new array<Object>;
        array<CargoBase> cargo = new array<CargoBase>;
        GetGame().GetObjectsAtPosition3D(position, 18, objects, cargo);
        float cover;
        foreach (Object object : objects)
        {
            if (!object) continue;
            if (object.IsBuilding()) cover += 2;
            else if (object.IsTree() || object.IsBush()) cover += 1;
        }
        return Math.Min(8, cover);
    }

    static float LegCost(vector from, vector to, bool countCover = true)
    {
        float distance = PredateHunterBrain.Distance(from, to);
        if (distance < 1) return 0;
        float previousHeight = GetGame().SurfaceY(from[0], from[2]);
        float maximumGrade;
        float cover;
        for (int i = 1; i <= 4; i++)
        {
            vector point = from + (to - from) * (i * 0.25);
            if (!Land(point)) return 1000000;
            float height = GetGame().SurfaceY(point[0], point[2]);
            float grade = Math.AbsFloat(height - previousHeight) / (distance * 0.25);
            if (grade > 0.75) return 1000000;
            maximumGrade = Math.Max(maximumGrade, grade);
            previousHeight = height;
            point[1] = height;
            if (countCover) cover += Cover(point);
        }
        return distance * 0.1 + maximumGrade * 60 - cover * 0.6;
    }

    static bool Plan(vector ownPosition, vector goal, out vector intermediate, PredateHunterState state)
    {
        if (!Land(goal)) return false;
        return TacticalBend(ownPosition, goal, intermediate, state) || NavmeshDetour(ownPosition, goal, intermediate);
    }

    protected static bool TacticalBend(vector ownPosition, vector goal, out vector intermediate, PredateHunterState state)
    {
        if (!Land(goal)) return false;
        vector forward = goal - ownPosition;
        forward[1] = 0;
        forward.Normalize();
        vector side = Vector(forward[2], 0, -forward[0]);
        vector middle = ownPosition + (goal - ownPosition) * 0.5;
        float offset = Math.Min(35, PredateHunterBrain.Distance(ownPosition, goal) * 0.3);
        float bestCost = 1000000;
        for (int i = -1; i <= 1; i++)
        {
            vector candidate = middle + side * (i * offset);
            if (!Land(candidate)) continue;
            candidate[1] = GetGame().SurfaceY(candidate[0], candidate[2]);
            vector sampled;
            if (!Snap(candidate, 8, sampled)) continue;
            candidate = sampled;
            float first = LegCost(ownPosition, candidate, false);
            float second = LegCost(candidate, goal, false);
            float cost = first + second;
            if (cost < 1000000)
            {
                cost -= Cover(candidate) * 1.2;
                if (state && (state.Mode == "search" || state.Mode == "investigate"))
                {
                    vector evidencePoint = state.SearchCenter;
                    evidencePoint[1] = GetGame().SurfaceY(evidencePoint[0], evidencePoint[2]) + 1.25;
                    PhxInteractionLayers terrain = PhxInteractionLayers.TERRAIN | PhxInteractionLayers.BUILDING | PhxInteractionLayers.ROADWAY;
                    if (!DayZPhysics.RayCastBullet(candidate + "0 1.6 0", evidencePoint, terrain, null, null, null, null, null)) cost -= 12;
                }
            }
            if (cost >= bestCost) continue;
            bestCost = cost;
            intermediate = candidate;
        }
        return bestCost < 1000000;
    }

    static bool NavmeshDetour(vector start, vector goal, out vector intermediate)
    {
        // A bridge deck is traversable even when terrain samples beneath it hit water.
        if (PredateHunterBrain.Distance(start, goal) > 1200) return false;
        PGFilter filter = ExpansionPathFilters.GetInstance().m_PathFilter_NoJumpClimb;
        array<vector> path = {};
        if (!CompletePath(start, goal, filter, path)) return false;
        for (int index = 1; index < path.Count() - 1; index++)
        {
            // Ignore the first mesh corners when they are already under this Operator.
            if (vector.DistanceSq(start, path[index]) < 16) continue;
            intermediate = path[index];
            return true;
        }
        intermediate = goal;
        return true;
    }

    protected static bool CompletePath(vector start, vector goal, PGFilter filter, array<vector> path)
    {
        if (!GetGame().GetWorld().GetAIWorld().FindPath(start, goal, filter, path)) return false;
        return path.Count() >= 2 && vector.DistanceSq(path[path.Count() - 1], goal) <= 16;
    }

    static bool LuxDestination(vector point, out vector destination)
    {
        float size = GetGame().GetWorld().GetWorldSize();
        if (!PredateInformationMath.FiniteVector(point) || point[0] <= 10 || point[2] <= 10 || point[0] >= size - 10 || point[2] >= size - 10) return false;
        if (Land(point)) point[1] = GetGame().SurfaceY(point[0], point[2]);
        else point = ExpansionStatic.GetSurfaceRoadPosition(point, RoadSurfaceDetection.CLOSEST);
        if (!Snap(point, 4, destination)) return false;
        return Land(destination) || GetGame().GetWaterDepth(destination) <= 0.5;
    }

    static bool PlanLux(vector start, vector goal, array<vector> waypoints, out bool swimming, PredateHunterState state)
    {
        swimming = false;
        vector bend;
        if (TacticalBend(start, goal, bend, state))
        {
            waypoints.Insert(bend);
            if (bend != goal) waypoints.Insert(goal);
            return true;
        }

        ExpansionPathFilters filters = ExpansionPathFilters.GetInstance();
        array<vector> path = {};
        if (!LuxConnectedPath(start, goal, filters.m_PathFilter_NoJumpClimb, path))
        {
            path.Clear();
            if (!LuxConnectedPath(start, goal, filters.m_PathFilter_NoJumpClimb_Swimming, path) && !LuxAlternateShorePath(start, goal, filters, path)) return false;
            swimming = true;
        }

        // Follow the native route corners to keep movement on the proven corridor.
        vector previous = start;
        for (int index = 1; index < path.Count() - 1; index++)
        {
            vector corner = path[index];
            if (PredateHunterBrain.Distance(previous, corner) <= 12) continue;
            waypoints.Insert(corner);
            previous = corner;
        }
        waypoints.Insert(goal);
        return true;
    }

    protected static bool LuxConnectedPath(vector start, vector goal, PGFilter filter, array<vector> path)
    {
        // A native search may stop at a tile boundary. Continue from proven nodes,
        // and use the path only when it reaches the original goal.
        vector cursor = start;
        path.Insert(cursor);
        array<vector> part = {};
        float remaining = PredateHunterBrain.Distance(cursor, goal);
        for (int leg = 0; leg < 6; leg++)
        {
            part.Clear();
            if (!GetGame().GetWorld().GetAIWorld().FindPath(cursor, goal, filter, part) || part.Count() < 2) return false;
            if (leg > 0 && PredateHunterBrain.Distance(cursor, part[0]) > 12) return false;
            vector end = part[part.Count() - 1];
            float left = PredateHunterBrain.Distance(end, goal);
            bool reached = vector.DistanceSq(end, goal) <= 16;
            if (!reached && remaining - left < 20) return false;
            for (int index = 1; index < part.Count(); index++) path.Insert(part[index]);
            if (reached) return true;
            cursor = end;
            remaining = left;
        }
        return false;
    }

    protected static bool LuxAlternateShorePath(vector start, vector goal, ExpansionPathFilters filters, array<vector> path)
    {
        if (!Land(start)) return false;
        bool nearWater;
        for (int sector = 0; sector < 8; sector++)
        {
            vector waterProbe = start + PredateInformationMath.BearingDirection(sector * 45) * 45;
            if (GetGame().SurfaceIsSea(waterProbe[0], waterProbe[2]) || GetGame().SurfaceIsPond(waterProbe[0], waterProbe[2]))
            {
                nearWater = true;
                break;
            }
        }
        if (!nearWater) return false;

        // A headland may be reachable from the water but have no outgoing swim link.
        // Probe an alternate nearby entry and require a dry approach before committing.
        float bearing = PredateMath.Bearing(start, goal);
        float maximumHeight = GetGame().SurfaceGetSeaLevel() + 12;
        array<int> turns = {0, -45, 45, -90, 90, -135, 135, 180};
        array<vector> approach = {};
        array<vector> crossing = {};
        int attempts;
        for (float radius = 30; radius <= 90; radius += 30)
        {
            foreach (int turn : turns)
            {
                vector point = start + PredateInformationMath.BearingDirection(bearing + turn) * radius;
                if (!Land(point)) continue;
                point[1] = GetGame().SurfaceY(point[0], point[2]);
                if (point[1] > maximumHeight) continue;
                vector entry;
                if (!Snap(point, 6, entry) || !Land(entry)) continue;
                approach.Clear();
                if (!CompletePath(start, entry, filters.m_PathFilter_NoJumpClimb, approach)) continue;

                attempts++;
                crossing.Clear();
                if (LuxConnectedPath(entry, goal, filters.m_PathFilter_NoJumpClimb_Swimming, crossing))
                {
                    path.Clear();
                    path.InsertAll(approach);
                    path.InsertAll(crossing);
                    return true;
                }
                if (attempts >= 4) return false;
            }
        }
        return false;
    }

    static bool PartOfAreaVisible(vector start, vector point, Object observer)
    {
        vector hit, normal;
        int component;
        return !DayZPhysics.RaycastRV(start, point, hit, normal, component, null, null, observer, false, false, ObjIntersectView, 0);
    }

    static void RecordObservedSectors(eAIBase actor, PredateHunterState state, float now)
    {
        vector eyes = actor.GetBonePositionWS(actor.GetBoneIndexByName("Head"));
        vector facing = actor.GetLookDirection();
        if (eyes == vector.Zero || !PredateInformationMath.FiniteVector(eyes)) return;
        float range = Math.Min(actor.m_eAI_ThreatDistanceLimit, actor.m_Expansion_Visibility * 1100);
        for (int sector = 0; sector < 8; sector++)
        {
            int bit = 1 << sector;
            if ((state.CheckedSectors & bit) != 0) continue;
            vector point = PredateHunterBrain.SearchSector(state, sector, now);
            if (!Land(point))
            {
                state.CheckedSectors |= bit;
                continue;
            }
            point[1] = GetGame().SurfaceY(point[0], point[2]) + 1;
            vector direction = point - eyes;
            if (direction.Length() > range || vector.Dot(direction.Normalized(), facing) < 0.7) continue;
            if (PartOfAreaVisible(eyes, point, actor)) state.CheckedSectors |= bit;
        }
    }
}
